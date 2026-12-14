"""Corte y archivo saliente simulado. Los bytes se publican con sus miembros."""

import csv
from datetime import UTC, datetime, time
from decimal import Decimal
from io import StringIO
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import Connection, bindparam, text

from app.core.api.errors import problema
from app.core.csv import celda_csv
from app.modules.aprobaciones.identidad import Actor
from app.modules.contabilidad import repository as contabilidad
from app.modules.interbancarias import ordenes
from app.modules.interbancarias.configuracion import incompleta
from app.modules.interbancarias.contratos import Lote
from app.modules.parametros import general
from app.modules.transacciones import nucleo

OPERAR = frozenset({"tib-lote-operar"})
ECUADOR = ZoneInfo("America/Guayaquil")
FORMATO = "TIB-SIM-1"
COLUMNAS = (
    ("IdOrden", "orden"),
    ("CodigoInstitucion", "institucion"),
    ("CuentaDestino", "cuenta_destino"),
    ("TipoCuentaDestino", "tipo_cuenta_destino"),
    ("TipoDocumentoBeneficiario", "tipo_documento"),
    ("DocumentoBeneficiario", "documento"),
    ("NombreBeneficiario", "beneficiario"),
    ("Principal", "monto"),
    ("Concepto", "concepto"),
)


def serializar(filas) -> bytes:
    salida = StringIO(newline="")
    escritor = csv.writer(salida)
    escritor.writerow(titulo for _, titulo in COLUMNAS)
    for fila in filas:
        escritor.writerow(
            celda_csv(f"{fila[c]:.2f}" if c == "Principal" else fila[c])
            for c, _ in COLUMNAS
        )
    return salida.getvalue().encode("utf-8")


def cortes(conn: Connection, fecha, agencia: str) -> set[time]:
    try:
        valor = general.valor(conn, "TIB_HORA_CORTE", fecha, agencia)
        if not isinstance(valor, list) or not valor:
            raise ValueError
        horas = {time.fromisoformat(hora) for hora in valor}
        if {hora.strftime("%H:%M") for hora in horas} != set(valor):
            raise ValueError
    except (ValueError, HTTPException):
        raise incompleta() from None
    return horas


def formatear(fila) -> Lote:
    return Lote(
        id_lote=fila["IdLote"],
        id_agencia=fila["IdAgencia"],
        corte=fila["FechaCorte"].replace(tzinfo=UTC),
        version_formato=fila["VersionFormato"],
        cantidad=fila["Cantidad"],
        monto_total=fila["MontoTotal"],
        sha256=bytes(fila["HashArchivo"]).hex(),
    )


def auditar(conn, datos, evento: str) -> None:
    conn.execute(
        text("""
        INSERT Transacciones.InterbancariaEvento
          (IdOrganizacion,IdAgencia,TipoObjetivo,IdObjetivo,Evento,Actor,IdFechaContable)
        VALUES (:org,:agencia,'LOTE',:id,:evento,:actor,:fecha)
        """),
        datos | {"evento": evento},
    )


def generar(
    conn: Connection, actor: Actor, agencia: str, clave: str, corte: datetime
) -> Lote:
    ordenes.exigir(actor, agencia, OPERAR)
    local = corte.astimezone(ECUADOR).replace(tzinfo=None)
    utc = corte.astimezone(UTC).replace(tzinfo=None)
    datos = {
        "org": actor.organizacion,
        "agencia": agencia,
        "clave": clave,
        "corte": utc,
    }
    bloqueo = conn.scalar(
        text("""
        DECLARE @r int;
        EXEC @r=sys.sp_getapplock @Resource=:recurso,@LockMode='Exclusive',
            @LockOwner='Transaction',@LockTimeout=15000;
        SELECT @r
        """),
        {"recurso": f"TIB:S:{actor.organizacion}:{agencia}"},
    )
    if bloqueo is None or bloqueo < 0:
        raise problema(409, "LOTE_EN_PROCESO", "Vuelva a intentar la generación.")
    previo = (
        conn.execute(
            text("""
        SELECT IdLote,IdAgencia,FechaCorte,VersionFormato,Cantidad,MontoTotal,HashArchivo
        FROM Transacciones.LoteInterbancario
        WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND Sentido='S' AND Clave=:clave
        """),
            datos,
        )
        .mappings()
        .one_or_none()
    )
    if previo is not None:
        if previo["FechaCorte"] != utc:
            raise problema(
                409, "CLAVE_REUTILIZADA", "La clave corresponde a otro corte."
            )
        return formatear(previo)
    ahora = nucleo.reloj(conn)
    if local > ahora or local.time() not in cortes(conn, local.date(), agencia):
        raise problema(
            409, "CORTE_NO_ELEGIBLE", "El corte no está habilitado o no ha ocurrido."
        )
    dia = contabilidad.obtener_por_fecha(conn, local.date())
    if dia is None or not dia["es_dia_contable"]:
        raise problema(409, "CORTE_NO_ELEGIBLE", "El corte requiere un día contable.")
    if (
        conn.scalar(
            text("""
        SELECT IdLote FROM Transacciones.LoteInterbancario
        WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND Sentido='S' AND FechaCorte=:corte
        """),
            datos,
        )
        is not None
    ):
        raise problema(409, "CORTE_YA_GENERADO", "Ya existe un lote para ese corte.")
    filas = (
        conn.execute(
            text("""
        SELECT o.IdOrden,i.Codigo AS CodigoInstitucion,o.CuentaDestino,o.TipoCuentaDestino,
               o.TipoDocumentoBeneficiario,o.DocumentoBeneficiario,o.NombreBeneficiario,o.Principal,o.Concepto
        FROM Transacciones.OrdenInterbancaria o WITH(UPDLOCK,HOLDLOCK)
        JOIN Catalogo.InstitucionFinanciera i ON i.IdInstitucion=o.IdInstitucion
        JOIN Contabilidad.FechaContable f ON f.IdFechaContable=o.IdFechaContable
        WHERE o.IdOrganizacion=:org AND o.IdAgencia=:agencia AND o.Estado='Aprobada' AND o.IdLote IS NULL
          AND f.Fecha<=:fecha_corte
          AND EXISTS (
            SELECT 1 FROM Transacciones.InterbancariaEvento e
            WHERE e.IdOrganizacion=o.IdOrganizacion AND e.IdAgencia=o.IdAgencia
              AND e.TipoObjetivo='ORDEN' AND e.IdObjetivo=o.IdOrden
              AND e.EstadoNuevo='Aprobada' AND e.FechaUtc<=:corte
          )
        ORDER BY o.IdOrden
        """),
            datos | {"fecha_corte": local.date()},
        )
        .mappings()
        .all()
    )
    if not filas:
        raise problema(
            409, "LOTE_VACIO", "No hay órdenes aprobadas elegibles para el corte."
        )
    total = sum((fila["Principal"] for fila in filas), Decimal(0))
    if total >= Decimal(10000000000000000):
        raise problema(
            409,
            "LOTE_EXCEDE_CAPACIDAD",
            "El monto del corte supera la precisión del lote.",
        )
    datos |= {"actor": actor.sujeto, "fecha": dia["id_fecha_contable"]}
    lote = (
        conn.execute(
            text("""
        INSERT Transacciones.LoteInterbancario
          (IdOrganizacion,IdAgencia,Sentido,Estado,Clave,FechaCorte,IdFechaContable,
           VersionFormato,Cantidad,MontoTotal,Archivo,CreadoPor)
        OUTPUT inserted.IdLote,inserted.IdAgencia,inserted.FechaCorte,inserted.VersionFormato,
               inserted.Cantidad,inserted.MontoTotal,inserted.HashArchivo
        VALUES (:org,:agencia,'S','Generado',:clave,:corte,:fecha,:formato,:cantidad,:total,:archivo,:actor)
        """),
            datos
            | {
                "formato": FORMATO,
                "cantidad": len(filas),
                "total": total,
                "archivo": serializar(filas),
            },
        )
        .mappings()
        .one()
    )
    ids = [fila["IdOrden"] for fila in filas]
    for inicio in range(0, len(ids), 1000):
        incorporar(conn, datos, lote["IdLote"], ids[inicio : inicio + 1000])
    auditar(conn, datos | {"id": lote["IdLote"]}, "TIB_LOTE_GENERADO")
    return formatear(lote)


def incorporar(conn: Connection, datos: dict, id_lote: int, ids: list[int]) -> None:
    parametros = datos | {"id": id_lote, "ordenes": ids}
    cambio = conn.execute(
        text("""
        UPDATE Transacciones.OrdenInterbancaria
        SET IdLote=:id,Estado='Enviada',VersionNegocio=VersionNegocio+1
        WHERE IdOrden IN :ordenes AND IdOrganizacion=:org AND IdAgencia=:agencia
          AND IdLote IS NULL AND Estado='Aprobada'
        """).bindparams(bindparam("ordenes", expanding=True)),
        parametros,
    )
    if cambio.rowcount != len(ids):
        raise problema(
            409, "LOTE_EN_PROCESO", "Las órdenes cambiaron durante el corte."
        )
    conn.execute(
        text("""
        INSERT Transacciones.InterbancariaEvento
          (IdOrganizacion,IdAgencia,TipoObjetivo,IdObjetivo,Evento,EstadoAnterior,EstadoNuevo,Actor,IdFechaContable)
        SELECT IdOrganizacion,IdAgencia,'ORDEN',IdOrden,'TIB_ORDEN_ENVIADA','Aprobada','Enviada',:actor,:fecha
        FROM Transacciones.OrdenInterbancaria WHERE IdLote=:id AND IdOrden IN :ordenes
        """).bindparams(bindparam("ordenes", expanding=True)),
        parametros,
    )


def descargar(
    conn: Connection, actor: Actor, agencia: str, id_lote: int
) -> tuple[Lote, bytes]:
    ordenes.exigir(actor, agencia, OPERAR)
    datos = {
        "org": actor.organizacion,
        "agencia": agencia,
        "id": id_lote,
        "actor": actor.sujeto,
    }
    fila = (
        conn.execute(
            text("""
        SELECT IdLote,IdAgencia,FechaCorte,VersionFormato,Cantidad,MontoTotal,HashArchivo,Archivo,IdFechaContable
        FROM Transacciones.LoteInterbancario
        WHERE IdLote=:id AND IdOrganizacion=:org AND IdAgencia=:agencia AND Sentido='S'
        """),
            datos,
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "LOTE_NO_ENCONTRADO", "No se encontró el lote.")
    auditar(conn, datos | {"fecha": fila["IdFechaContable"]}, "TIB_LOTE_DESCARGADO")
    return formatear(fila), bytes(fila["Archivo"])
