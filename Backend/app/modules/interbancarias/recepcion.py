"""Prevalidación, reserva de referencias y aplicación atómica de lotes entrantes."""

import hashlib
import json
from contextlib import contextmanager
from dataclasses import asdict
from decimal import Decimal
from itertools import batched
from uuid import uuid4

from sqlalchemy import Connection, bindparam, text
from sqlalchemy.exc import SQLAlchemyError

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
from app.modules.interbancarias import archivo_recibido as archivo
from app.modules.interbancarias import configuracion, finanzas, lotes, ordenes, trabajos
from app.modules.interbancarias.modelos import Intencion
from app.modules.parametros.general import verificar_funcion
from app.modules.transacciones import nucleo
from app.modules.transacciones.contabilidad_ventanilla import configuracion_canal

OPERACION = "TIB-LOTE"
OBJETIVO = "LoteInterbancarioRecibido"
PREPARAR = "tib-recibidas-preparar"
APROBAR = "tib-recibidas:aprobar"
LECTURA = frozenset({PREPARAR, APROBAR})
ROLES = frozenset({"CONTADOR", "SUPERVISOR"})
HITOS = ("I04", "I05")


def exigir_preparacion(actor: Actor, agencia: str) -> None:
    ordenes.exigir(actor, agencia, frozenset({PREPARAR}))
    if ROLES.isdisjoint(actor.roles):
        raise problema(
            403, "SIN_PERMISO", "Falta el rol operativo para preparar el lote."
        )


def catalogo(conn: Connection, org: str, agencia: str, fecha):
    cfg = configuracion.cargar(conn, org, agencia, fecha, HITOS)
    if any(c.canal != "SIS" for c in cfg.values()):
        raise configuracion.incompleta()
    for c in cfg.values():
        configuracion_canal(conn, c.tipo, c.id_canal, c.canal, sin_jornada=True)
    tipo_credito = nucleo.tipo_configurado(conn, cfg["I04"].tipo)
    if tipo_credito["Naturaleza"] != "C" or not tipo_credito["AfectaSaldo"]:
        raise configuracion.incompleta()
    finanzas._lineas(conn, cfg["I05"], fecha, Decimal(1), None)
    return cfg


def huella(registros) -> bytes:
    firma = hashlib.sha256()
    for fila in registros:
        contenido = congelar(
            {
                "linea": [
                    fila["NumeroLinea"],
                    fila["CuentaDestino"],
                    f"{fila['Monto']:.2f}",
                    fila["Ordenante"],
                    fila["Referencia"],
                    fila["Validacion"],
                ]
            }
        )
        firma.update(contenido.huella)
    return firma.digest()


def cuentas(conn: Connection, numeros, agencia: str, *, bloquear: bool):
    consulta = text("""
        SELECT NumeroCuenta,IdCuenta,IdSubProducto FROM Cuentas.Cuenta
        WHERE IdAgencia=:agencia AND NumeroCuenta IN :numeros
        """).bindparams(bindparam("numeros", expanding=True))
    bloqueante = text("""
        SELECT NumeroCuenta,IdCuenta,IdSubProducto FROM Cuentas.Cuenta WITH(UPDLOCK,HOLDLOCK)
        WHERE IdAgencia=:agencia AND NumeroCuenta IN :numeros
        """).bindparams(bindparam("numeros", expanding=True))
    resultado = {}
    for grupo in batched(sorted(set(numeros)), 500):
        filas = (
            conn.execute(
                bloqueante if bloquear else consulta,
                {
                    "agencia": agencia,
                    "numeros": grupo,
                },
            )
            .mappings()
            .all()
        )
        for c in filas:
            operable, motivos = cuenta_operable(conn, c["IdCuenta"], "C", "SIS")
            resultado[c["NumeroCuenta"].strip()] = (c, None if operable else motivos[0])
    return resultado


def referencias(conn: Connection, org: str, lineas: list[archivo.Linea]) -> set[str]:
    stmt = text("""
        SELECT Referencia FROM Transacciones.TransferenciaRecibida
        WHERE IdOrganizacion=:org AND RedReferencia=:red AND Estado<>'Rechazada' AND Referencia IN :refs
        """).bindparams(bindparam("refs", expanding=True))
    resultado = set()
    for grupo in batched(sorted({linea.referencia for linea in lineas}), 500):
        resultado.update(
            conn.execute(
                stmt, {"org": org, "red": archivo.FORMATO, "refs": grupo}
            ).scalars()
        )
    return resultado


def prevalidar(
    lineas: list[archivo.Linea], existentes: set[str], destinos
) -> list[dict]:
    vistas = set()
    filas = []
    for numero, linea in enumerate(lineas, 1):
        duplicada = linea.referencia in vistas or linea.referencia in existentes
        vistas.add(linea.referencia)
        _, motivo = destinos.get(linea.cuenta, (None, "CUENTA_NO_ENCONTRADA"))
        filas.append(
            {
                "NumeroLinea": numero,
                "Referencia": linea.referencia,
                "CuentaDestino": linea.cuenta,
                "Monto": linea.monto,
                "Ordenante": linea.ordenante,
                "Estado": "Rechazada" if duplicada else "Pendiente",
                "Validacion": "REFERENCIA_DUPLICADA"
                if duplicada
                else motivo or "CUENTA_ELEGIBLE",
            }
        )
    return filas


def buscar(conn: Connection, org: str, agencia: str, id_lote: int):
    fila = (
        conn.execute(
            text("""
        SELECT IdLote,IdAgencia,IdOrganizacion,Estado,CreadoPor,VersionFormato,Cantidad,
               MontoTotal,HashArchivo,HuellaValidacion,IdFechaContable,FechaCreacion,IdSolicitudRecepcion
        FROM Transacciones.LoteInterbancario WITH(UPDLOCK,HOLDLOCK)
        WHERE IdLote=:id AND IdOrganizacion=:org AND IdAgencia=:agencia AND Sentido='E'
        """),
            {"org": org, "agencia": agencia, "id": id_lote},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "LOTE_NO_ENCONTRADO", "No se encontró el lote recibido.")
    return fila


def registros(conn: Connection, id_lote: int):
    return (
        conn.execute(
            text("""
        SELECT IdRecibida,NumeroLinea,CuentaDestino,Monto,Ordenante,Referencia,Validacion,Estado,Motivo
        FROM Transacciones.TransferenciaRecibida WHERE IdLote=:id ORDER BY NumeroLinea
        """),
            {"id": id_lote},
        )
        .mappings()
        .all()
    )


def presentar(
    conn: Connection, actor: Actor, agencia: str, clave: str, original: bytes
) -> int:
    exigir_preparacion(actor, agencia)
    org = actor.organizacion
    hash_archivo = hashlib.sha256(original).digest()
    datos = {"org": org, "agencia": agencia, "clave": clave, "hash": hash_archivo}
    permiso = conn.scalar(
        text("""
        DECLARE @r int;
        EXEC @r=sys.sp_getapplock @Resource=:recurso,@LockMode='Exclusive',
            @LockOwner='Transaction',@LockTimeout=15000;
        SELECT @r
        """),
        {"recurso": f"TIB:E:{org}"},
    )
    if permiso is None or permiso < 0:
        raise problema(
            409, "RECEPCION_OCUPADA", "Vuelva a intentar con la misma clave."
        )
    previo = (
        conn.execute(
            text("""
        SELECT IdLote,IdAgencia,Clave,HashArchivo,CreadoPor
        FROM Transacciones.LoteInterbancario
        WHERE IdOrganizacion=:org AND Sentido='E' AND
          (HashArchivo=:hash OR (IdAgencia=:agencia AND Clave=:clave))
        ORDER BY CASE WHEN IdAgencia=:agencia AND Clave=:clave THEN 0 ELSE 1 END
        """),
            datos,
        )
        .mappings()
        .first()
    )
    if previo is not None:
        if (
            previo["IdAgencia"] == agencia
            and previo["Clave"] == clave
            and previo["CreadoPor"] == actor.sujeto
            and bytes(previo["HashArchivo"]) == hash_archivo
        ):
            return int(previo["IdLote"])
        raise problema(
            409, "CARGA_DUPLICADA", "El archivo o la clave de recepción ya existe."
        )
    ahora = nucleo.reloj(conn)
    verificar_funcion(conn, configuracion.RECEPCION, ahora.date(), agencia)
    lineas = archivo.analizar(original, *archivo.limites(conn, ahora.date(), agencia))
    dia = nucleo.fecha_contable(conn, ahora)
    fecha = contabilidad.obtener_por_id(conn, dia)
    if fecha is None:
        raise configuracion.incompleta()
    cfg = catalogo(conn, org, agencia, fecha["fecha"])
    filas = prevalidar(
        lineas,
        referencias(conn, org, lineas),
        cuentas(conn, (fila.cuenta for fila in lineas), agencia, bloquear=False),
    )
    pendiente = any(f["Estado"] == "Pendiente" for f in filas)
    estado = "Pendiente" if pendiente else "Rechazado"
    resumen = datos | {
        "actor": actor.sujeto,
        "fecha": dia,
        "archivo": original,
        "cantidad": len(filas),
        "total": sum(linea.monto for linea in lineas),
        "huella": huella(filas),
        "estado": estado,
        "formato": archivo.FORMATO,
    }
    id_lote = conn.execute(
        text("""
        INSERT Transacciones.LoteInterbancario
          (IdOrganizacion,IdAgencia,Sentido,Estado,Clave,FechaCorte,IdFechaContable,VersionFormato,
           Cantidad,MontoTotal,Archivo,CreadoPor,HuellaValidacion)
        OUTPUT inserted.IdLote
        VALUES (:org,:agencia,'E',:estado,:clave,SYSUTCDATETIME(),:fecha,:formato,
                :cantidad,:total,:archivo,:actor,:huella)
        """),
        resumen,
    ).scalar_one()
    conn.execute(
        text("""
        INSERT Transacciones.TransferenciaRecibida
          (IdLote,IdOrganizacion,IdAgencia,NumeroLinea,RedReferencia,Referencia,
           CuentaDestino,Ordenante,Monto,Estado,Motivo,Validacion)
        VALUES (:id,:org,:agencia,:NumeroLinea,:red,:Referencia,:CuentaDestino,:Ordenante,
                :Monto,:Estado,CASE WHEN :Estado='Rechazada' THEN :Validacion ELSE NULL END,:Validacion)
        """),
        [
            f | {"id": id_lote, "org": org, "agencia": agencia, "red": archivo.FORMATO}
            for f in filas
        ],
    )
    lotes.auditar(conn, resumen | {"id": id_lote}, "TIB_LOTE_RECIBIDO")
    if pendiente:
        identidad = {
            "org": org,
            "archivo": hash_archivo.hex(),
            "huella": resumen["huella"].hex(),
            "id_actor": actor.id_interno,
            "configuracion": {hito: asdict(c) for hito, c in cfg.items()},
        }
        trabajos.encolar(
            conn,
            Intencion(
                org,
                agencia,
                uuid4(),
                OPERACION,
                OBJETIVO,
                str(id_lote),
                actor.sujeto,
                fecha["fecha"],
                identidad,
                False,
            ),
            "Publicar",
        )
    return id_lote


def verificar_lote(lote, filas, contenido) -> None:
    if (
        lote["Estado"] != "Pendiente"
        or lote["HuellaValidacion"] is None
        or contenido["archivo"] != bytes(lote["HashArchivo"]).hex()
        or contenido["huella"] != bytes(lote["HuellaValidacion"]).hex()
        or contenido["huella"] != huella(filas).hex()
        or lote["Cantidad"] != len(filas)
        or lote["MontoTotal"] != sum(f["Monto"] for f in filas)
        or any(
            (f["Estado"] == "Rechazada") != (f["Validacion"] == "REFERENCIA_DUPLICADA")
            for f in filas
        )
    ):
        raise problema(
            409,
            "SOLICITUD_DESACTUALIZADA",
            "El lote no coincide con la validación presentada.",
        )


_AISLAMIENTOS = {
    1: "SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED",
    2: "SET TRANSACTION ISOLATION LEVEL READ COMMITTED",
    3: "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ",
    4: "SET TRANSACTION ISOLATION LEVEL SERIALIZABLE",
    5: "SET TRANSACTION ISOLATION LEVEL SNAPSHOT",
}


@contextmanager
def proteger_lecturas(conn: Connection):
    # SQL Server conserva hasta el commit los bloqueos adquiridos bajo SERIALIZABLE,
    # incluso si se restablece el aislamiento antes de ejecutar el resto del lote.
    if not conn.in_transaction():
        raise RuntimeError("La precarga requiere una transacci?n activa.")
    previo = conn.exec_driver_sql(
        "SELECT transaction_isolation_level FROM sys.dm_exec_sessions WHERE session_id=@@SPID"
    ).scalar_one()
    if previo not in _AISLAMIENTOS:
        raise configuracion.incompleta()
    if previo == 4:
        yield
        return
    conn.exec_driver_sql(_AISLAMIENTOS[4])
    try:
        yield
    finally:
        try:
            conn.exec_driver_sql(_AISLAMIENTOS[previo])
        except SQLAlchemyError:
            conn.invalidate()
            raise


def preparar_creditos(conn: Connection, destinos, cfg, fecha, agencia):
    subproductos = sorted(
        {
            cuenta["IdSubProducto"]
            for cuenta, motivo in destinos.values()
            if motivo is None
        }
    )
    if not subproductos:
        return {}, None
    with proteger_lecturas(conn):
        capitales = {
            sub: cuenta_contable(conn, sub, "CAPITAL", fecha) for sub in subproductos
        }
        contexto = finanzas.contexto_registro(conn, cfg, agencia)
    if not finanzas.bloquear_numeracion(conn):
        raise problema(503, "NUMERACION_NO_DISPONIBLE", "La numeraci?n est? ocupada.")
    return capitales, contexto


def confirmar_lineas(
    conn: Connection, efectos: list[dict], org: str, agencia: str, fecha: int
) -> None:
    conn.execute(
        text("""
        DECLARE @sinConteo bit=CASE WHEN (@@OPTIONS & 512)=512 THEN 1 ELSE 0 END;
        BEGIN TRY
        SET NOCOUNT ON;
        DECLARE @e table (
            id bigint PRIMARY KEY, hito varchar(4) COLLATE DATABASE_DEFAULT,
            tx bigint, asiento int, cuenta int, capital int,
            estado varchar(12) COLLATE DATABASE_DEFAULT, motivo varchar(60) COLLATE DATABASE_DEFAULT
        );
        INSERT @e (id,hito,tx,asiento,cuenta,capital,estado,motivo)
        SELECT id,hito,tx,asiento,cuenta,capital,estado,motivo
        FROM OPENJSON(CAST(:efectos AS nvarchar(max))) WITH (
            id bigint, hito varchar(4), tx bigint, asiento int, cuenta int,
            capital int, estado varchar(12), motivo varchar(60)
        );
        IF EXISTS (
            SELECT 1 FROM @e e
            JOIN Transacciones.TransferenciaRecibida r ON r.IdRecibida=e.id
            OUTER APPLY (
                SELECT SUM(CASE WHEN m.TipoMovimiento='CREDITO' THEN m.Monto ELSE -m.Monto END) AS Neto
                FROM Contabilidad.MovimientosContables m
                WHERE m.IdAsientoContable=e.asiento AND m.IdCuentaContable=e.capital
                  AND m.IdAgencia=:agencia AND m.IdTransaccion=e.tx
            ) capital
            WHERE e.hito='I04' AND (capital.Neto IS NULL OR capital.Neto<>r.Monto)
        )
            THROW 58261,N'El asiento recibido no acredita el principal a CAPITAL.',1;
        UPDATE r SET Estado=e.estado,ReservaReferencia=1,IdCuenta=e.cuenta,
                     Motivo=e.motivo,VersionNegocio=r.VersionNegocio+1
        FROM Transacciones.TransferenciaRecibida r JOIN @e e ON e.id=r.IdRecibida
        WHERE r.Estado='Pendiente' AND r.IdOrganizacion=:org AND r.IdAgencia=:agencia;
        IF @@ROWCOUNT<>:cantidad
            THROW 58262,N'Las l?neas recibidas cambiaron durante la aplicaci?n.',1;
        INSERT Transacciones.InterbancariaEfecto
          (IdOrganizacion,IdAgencia,IdRecibida,Etapa,Hito,IdFechaContable,IdTransaccion,IdAsiento)
        SELECT :org,:agencia,id,'Ingreso',hito,:fecha,tx,asiento FROM @e;
        INSERT Transacciones.InterbancariaEvento
          (IdOrganizacion,IdAgencia,TipoObjetivo,IdObjetivo,Evento,EstadoAnterior,
           EstadoNuevo,Actor,IdFechaContable,CodigoMotivo)
        SELECT :org,:agencia,'RECIBIDA',id,'TIB_RECIBIDA_APLICADA','Pendiente',estado,'sistema',:fecha,motivo
        FROM @e;
        IF @sinConteo=0 SET NOCOUNT OFF;
        END TRY
        BEGIN CATCH
            IF @sinConteo=0 SET NOCOUNT OFF;
            THROW;
        END CATCH;
        """),
        {
            "efectos": json.dumps(efectos, separators=(",", ":")),
            "org": org,
            "agencia": agencia,
            "fecha": fecha,
            "cantidad": len(efectos),
        },
    )


def aplicar(
    conn: Connection, lote, filas, id_actor: int, id_solicitud: int, contenido
) -> None:
    verificar_lote(lote, filas, contenido)
    agencia, org = lote["IdAgencia"], lote["IdOrganizacion"]
    fecha = finanzas.fecha_operacion(conn)
    cfg = {
        hito: configuracion.Configuracion(**contenido["configuracion"][hito])
        for hito in HITOS
    }
    pendientes = [fila for fila in filas if fila["Estado"] == "Pendiente"]
    destinos = cuentas(
        conn, (fila["CuentaDestino"] for fila in pendientes), agencia, bloquear=True
    )
    capitales, contexto = preparar_creditos(
        conn, destinos, cfg["I04"], fecha.fecha, agencia
    )
    efectos = []
    for f in pendientes:
        id_ = f["IdRecibida"]
        cuenta, motivo = destinos.get(
            f["CuentaDestino"], (None, "CUENTA_NO_ENCONTRADA")
        )
        hito = "I05" if motivo else "I04"
        clave = f"TIB:E:{id_}:{hito}"
        monto = f["Monto"]
        if cuenta is not None and motivo is None:
            id_cuenta = cuenta["IdCuenta"]
            capital = capitales[cuenta["IdSubProducto"]]
            tx, asiento = finanzas.registrar(
                conn,
                cfg=cfg[hito],
                fecha=fecha,
                agencia=agencia,
                cuenta=id_cuenta,
                monto=monto,
                id_actor=id_actor,
                capital=capital,
                evento=clave,
                naturaleza="C",
                contexto=contexto,
            )
            estado = "Aplicada"
        else:
            tx, id_cuenta, capital, estado = None, None, None, "EnTransito"
            try:
                asiento = generar_asiento(
                    conn,
                    OperacionContable(
                        cfg[hito].plantilla,
                        clave,
                        agencia,
                        fecha.id_dia,
                        id_actor,
                        fecha.ahora,
                        {"PRINCIPAL": monto},
                    ),
                )
            except ErrorContable:
                raise configuracion.incompleta() from None
        efectos.append(
            {
                "id": id_,
                "hito": hito,
                "tx": tx,
                "asiento": asiento,
                "cuenta": id_cuenta,
                "capital": capital,
                "estado": estado,
                "motivo": motivo,
            }
        )
    if efectos:
        confirmar_lineas(conn, efectos, org, agencia, fecha.id_dia)
    conn.execute(
        text("""
        UPDATE Transacciones.LoteInterbancario SET Estado='Aplicado',IdSolicitudRecepcion=:solicitud
        WHERE IdLote=:id AND Estado='Pendiente'
        """),
        {"id": lote["IdLote"], "solicitud": id_solicitud},
    )
    lotes.auditar(
        conn,
        {
            "org": org,
            "agencia": agencia,
            "id": lote["IdLote"],
            "actor": "sistema",
            "fecha": fecha.id_dia,
        },
        "TIB_LOTE_RECIBIDO_APLICADO",
    )


def cerrar_sin_aplicar(conn: Connection, intencion: Intencion, estado: str) -> None:
    id_lote = int(intencion.id_objetivo)
    lote = buscar(conn, intencion.organizacion, intencion.agencia, id_lote)
    if lote["Estado"] != "Pendiente":
        return
    datos = {
        "org": intencion.organizacion,
        "agencia": intencion.agencia,
        "id": id_lote,
        "actor": "sistema",
        "fecha": lote["IdFechaContable"],
        "estado": estado,
    }
    conn.execute(
        text("""
        UPDATE Transacciones.TransferenciaRecibida SET
            Estado='Rechazada',Motivo='LOTE_NO_APROBADO',VersionNegocio=VersionNegocio+1
        WHERE IdLote=:id AND Estado='Pendiente'
        """),
        datos,
    )
    conn.execute(
        text("""
        UPDATE Transacciones.LoteInterbancario SET Estado=:estado WHERE IdLote=:id AND Estado='Pendiente'
        """),
        datos,
    )
    lotes.auditar(conn, datos, "TIB_LOTE_RECIBIDO_CERRADO")


def detalle(conn: Connection, actor: Actor, agencia: str, id_lote: int):
    ordenes.exigir(actor, agencia, LECTURA)
    cola = (
        conn.execute(
            text("""
        SELECT Tipo,Estado,IdSolicitud,Resultado,CodigoError FROM Transacciones.InterbancariaTrabajo
        WHERE IdOrganizacion=:org AND IdAgencia=:agencia AND TipoObjetivo=:tipo AND IdObjetivo=:id
        """),
            {
                "org": actor.organizacion,
                "agencia": agencia,
                "tipo": OBJETIVO,
                "id": str(id_lote),
            },
        )
        .mappings()
        .all()
    )
    lote = buscar(conn, actor.organizacion, agencia, id_lote)
    return lote, cola
