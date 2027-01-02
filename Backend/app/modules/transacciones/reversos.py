"""E7-08. La escritura financiera solo se ejecuta desde la aprobación E0-08."""

from datetime import date, datetime
from decimal import Decimal
from secrets import token_hex
from typing import Any

from fastapi import HTTPException
from pydantic import ConfigDict, Field
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.aprobaciones import identidad
from app.modules.aprobaciones.auditoria import ContextoAuditoria, encolar
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.caja import inventario
from app.modules.caja import repository as caja
from app.modules.caja.schemas import DesgloseLista, sin_denominaciones_repetidas
from app.modules.caja.service import (
    decimal,
    desglose_json,
    monto_de_desglose,
)
from app.modules.caja.transferencias import ENVIO as TRANSFERENCIA
from app.modules.catalogos.motivos_reverso import nombre_vigente
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.asientos import reversar_asientos_transaccion
from app.modules.contabilidad.service import (
    ahora_ecuador,
    fijar_fecha_contable,
    obtener_fecha_contable_actual,
)
from app.modules.cuentas import certificados_libro as libro
from app.modules.cuentas import intereses_ajuste
from app.modules.parametros.general import verificar_funcion
from app.modules.transacciones import repository as repo
from app.modules.transacciones import service
from app.modules.transacciones.cobro_ventanilla import PREFIJO_COBRO
from app.modules.transacciones.contabilidad_ventanilla import configuracion_canal
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
    reservar_comprobante_ventanilla,
)

CODIGO = "TRX-REVERSAR"
FUNCION = "FUNCION_TRANSACCION_REVERSO"
OBJETIVO = "Transaccion"
EVENTO_OPERADOR = "REVERSAR_TRANSACCION"
OPUESTO = {"C": "D", "D": "C"}
# E7-10: el aporte a certificados se reversa como un depósito (#405). La
# redención pagada en efectivo no es reversible y queda fuera de esta lista.
APORTE = "Aporte_Certificado"
INGRESOS = ("Deposito", APORTE)
REVERSABLES = (*INGRESOS, "Retiro", TRANSFERENCIA)


def exigir_control_denominaciones(conn: Connection) -> None:
    disponible = conn.scalar(
        text("""
            SELECT CASE WHEN OBJECT_ID(N'Caja.InventarioJornada',N'U') IS NOT NULL
                        AND OBJECT_ID(N'Caja.MovimientoCajaDenominacion',N'U') IS NOT NULL
                        THEN 1 ELSE 0 END
        """)
    )
    if disponible != 1:
        raise problema(
            503,
            "INVENTARIO_DENOMINACIONES_PENDIENTE",
            "Ventanilla requiere inventario por denominación antes de activar el reverso.",
        )


class MotivoReverso(CamelModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    # Transaccion.MotivoReverso admite 300 caracteres.
    motivo: str = Field(min_length=1, max_length=300)
    codigo_motivo: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$"
    )
    desglose: DesgloseLista | None = None
    # PAR-I05: desde qué día deja de contar la operación. Sin ella, desde hoy.
    fecha_valor: date | None = None


class PropuestaReverso(MotivoReverso):
    id_solicitante: int = Field(gt=0)
    organizacion: str
    ip: str = Field(max_length=45)
    # Lo que vio quien pidió el reverso; si cambia antes de aplicarlo, se pide otro.
    ajustes_interes: dict[str, str] | None = None


def _ya_reversada() -> HTTPException:
    return problema(409, "YA_REVERSADA", "La transacción ya tiene un reverso.")


def operacion_original(
    conn: Connection, id_original: int, agencia: str | None, *, bloquear: bool = True
) -> repo.Fila:
    original = repo.obtener_transaccion(conn, id_original, bloquear=bloquear)
    if original is None or str(original["AgenciaOperacion"]).strip() != agencia:
        raise service.transaccion_no_encontrada()
    if original["Estado"] == "Reversada" or repo.existe_reverso(conn, id_original):
        raise _ya_reversada()
    if original["TipoOperacion"] != "Normal" or original["Estado"] != "Completada":
        raise problema(
            409, "TRANSACCION_NO_REVERSABLE", "La operación no está completada."
        )
    if (
        original["TipoTransaccion"] not in REVERSABLES
        or original["IdJornadaCaja"] is None
        or original["IdTarjeta"] is not None
        or original["IdTerminal"] is not None
        or (original["IdCuentaDestino"] is not None)
        != (original["TipoTransaccion"] == TRANSFERENCIA)
    ):
        raise problema(
            409, "REVERSO_NO_SOPORTADO", "El productor no admite el reverso integral."
        )
    # NULL deja la política al alcance de #405; un 0 explícito la prohíbe.
    if (
        conn.scalar(
            text("""
                SELECT 1 FROM Transacciones.TipoTransaccion
                WHERE CodigoTipo=:tipo AND EsReversible=0
            """),
            {"tipo": original["TipoTransaccion"]},
        )
        == 1
    ):
        raise problema(
            409, "REVERSO_NO_SOPORTADO", "El catálogo no permite reversar este tipo."
        )
    return original


def _jornada_solicitante(conn: Connection, cajero: int, agencia: str | None) -> int:
    jornada = caja.jornada_abierta_de_usuario(conn, cajero)
    if jornada is None or str(jornada["IdAgencia"]).strip() != agencia:
        raise problema(
            409,
            "JORNADA_REQUERIDA",
            "Abra una jornada vigente en la agencia de la operación.",
        )
    try:
        caja.exigir_jornada_en_dia_contable(conn, jornada)
    except HTTPException as exc:
        if (
            isinstance(exc.detail, dict)
            and exc.detail.get("code") == "JORNADA_FUERA_DE_CORTE"
        ):
            raise problema(
                409, "JORNADA_REQUERIDA", "Cierre la jornada vencida y abra otra."
            ) from None
        raise
    id_jornada = int(jornada["IdJornadaCaja"])
    if caja.obtener_cuadre_de_jornada(conn, id_jornada) is not None:
        raise problema(409, "JORNADA_REQUERIDA", "La jornada está en cuadre.")
    if not caja.dotacion_inicial_registrada(conn, id_jornada):
        raise problema(
            409, "JORNADA_REQUERIDA", "La jornada no tiene dotación inicial."
        )
    return id_jornada


def _movimientos(conn: Connection, id_original: int) -> list[repo.Fila]:
    filas = repo.movimientos_de_transaccion(conn, id_original)
    if not filas:
        raise problema(
            409,
            "TRANSACCION_INCONSISTENTE",
            "La operación no tiene movimientos de cuenta.",
        )
    return filas


def cobros_de(conn: Connection, original: repo.Fila) -> list[repo.Fila]:
    filas = (
        conn.execute(
            text("""
            SELECT IdTransaccionCobro,MontoAplicado
            FROM Transacciones.TransaccionComision WITH (HOLDLOCK)
            WHERE IdTransaccion=:id AND MontoAplicado>0
            ORDER BY IdTransaccionCobro
        """),
            {"id": original["IdTransaccion"]},
        )
        .mappings()
        .all()
    )
    cobros = []
    for fila in filas:
        if fila["IdTransaccionCobro"] is None:
            raise problema(
                409, "COMISION_SIN_TRAZABILIDAD", "El cobro requiere conciliación."
            )
        cobro = repo.obtener_transaccion(
            conn, fila["IdTransaccionCobro"], bloquear=True
        )
        if (
            cobro is None
            or cobro["TipoTransaccion"] != "Cobro_Comision"
            or cobro["TipoOperacion"] != "Normal"
            or cobro["Estado"] != "Completada"
            or cobro["IdTransaccionRelacionada"] != original["IdTransaccion"]
            or cobro["IdCuenta"]
            not in (original["IdCuenta"], original["IdCuentaDestino"])
            or cobro["AgenciaOperacion"] != original["AgenciaOperacion"]
            or cobro["IdJornadaCaja"] is not None
            or cobro["Monto"] != fila["MontoAplicado"]
            or repo.existe_reverso(conn, fila["IdTransaccionCobro"])
        ):
            raise problema(
                409, "COMISION_SIN_TRAZABILIDAD", "El cobro requiere conciliación."
            )
        movimientos = _movimientos(conn, cobro["IdTransaccion"])
        if (
            len(movimientos) != 1
            or movimientos[0]["IdCuenta"] != cobro["IdCuenta"]
            or str(movimientos[0]["TipoMovimiento"]).strip() != "D"
            or movimientos[0]["Monto"] != cobro["Monto"]
        ):
            raise problema(
                409, "COMISION_SIN_TRAZABILIDAD", "El cobro requiere conciliación."
            )
        cobros.append(cobro)
    return cobros


def _cuenta_activada(conn: Connection, original: repo.Fila) -> int | None:
    if original["TipoTransaccion"] not in (*INGRESOS, TRANSFERENCIA):
        return None
    cuenta = (
        original["IdCuentaDestino"]
        if original["TipoTransaccion"] == TRANSFERENCIA
        else original["IdCuenta"]
    )
    return (
        cuenta
        if conn.scalar(
            text("""
            SELECT 1 FROM Cuentas.Cuenta c
            WHERE c.IdCuenta=:cuenta AND c.FechaActivacion IS NOT NULL
              AND EXISTS (
                  SELECT 1 FROM Cuentas.CuentaEvento e
                  WHERE e.IdCuenta=c.IdCuenta AND e.TipoEvento='Activacion'
                    AND e.EstadoAnterior='PendienteDeposito' AND e.FechaEvento=c.FechaActivacion
              )
              AND :id=(
                  SELECT MIN(m.IdTransaccion) FROM Cuentas.MovimientoTransaccion m
                  WHERE m.IdCuenta=c.IdCuenta AND m.TipoMovimiento='C'
              )
              AND NOT EXISTS (
                  SELECT 1 FROM Cuentas.MovimientoTransaccion m
                  WHERE m.IdCuenta=c.IdCuenta AND m.IdTransaccion<>:id
                    AND NOT EXISTS (
                        SELECT 1 FROM Transacciones.TransaccionComision r
                        WHERE r.IdTransaccion=:id AND r.IdTransaccionCobro=m.IdTransaccion
                    )
              )
        """),
            {"id": original["IdTransaccion"], "cuenta": cuenta},
        )
        else None
    )


def _redencion_aprobada(conn: Connection, cuenta: int) -> bool:
    return (
        conn.scalar(
            text("""
                SELECT 1 FROM Cuentas.RedencionAportes WITH (UPDLOCK,HOLDLOCK)
                WHERE IdCuenta=:cuenta
            """),
            {"cuenta": cuenta},
        )
        == 1
    )


def _restaurar_apertura(conn: Connection, cuenta: int, actor: int) -> None:
    conn.execute(
        text("""
            SET NOCOUNT ON;
            UPDATE Cuentas.Cuenta SET Estado='PendienteDeposito',FechaActivacion=NULL
            WHERE IdCuenta=:cuenta AND Estado='Activa' AND Saldo=0 AND SaldoRetenido=0;
            IF @@ROWCOUNT<>1
                THROW 57729, N'No se puede restaurar la apertura de la cuenta.', 1;
            INSERT Cuentas.CuentaEvento
                (IdCuenta,TipoEvento,EstadoAnterior,EstadoActual,Detalle,RealizadoPor,IdAgencia)
            SELECT IdCuenta,'ReversoActivacion','Activa','PendienteDeposito',
                   N'Reverso aprobado del primer deposito',:actor,IdAgencia
            FROM Cuentas.Cuenta WHERE IdCuenta=:cuenta;
        """),
        {"cuenta": cuenta, "actor": actor},
    )


def _validar_reverso(
    conn: Connection, objetivo: Objetivo, datos: PropuestaReverso
) -> tuple[repo.Fila, int, repo.Fila | None, list[repo.Fila]]:
    # El productor monetario toma primero la jornada y luego la cuenta.
    # Leer la original antes de la jornada solo para validar alcance y duplicados.
    id_original = int(objetivo.id)
    vista = repo.obtener_transaccion(conn, id_original)
    if vista is None or str(vista["AgenciaOperacion"]).strip() != objetivo.agencia:
        raise service.transaccion_no_encontrada()
    if vista["Estado"] == "Reversada":
        raise _ya_reversada()
    jornada = _jornada_solicitante(conn, datos.id_solicitante, objetivo.agencia)
    original = operacion_original(conn, id_original, objetivo.agencia)
    if (
        original["TipoTransaccion"] == "Deposito"
        and conn.execute(
            text("""
            SELECT 1 FROM Credito.CreditoCancelacionEfectivo v WITH (UPDLOCK,HOLDLOCK)
            JOIN Transacciones.Transaccion p WITH (HOLDLOCK) ON p.IdTransaccion=v.IdPago
            WHERE v.IdDeposito=:deposito AND p.Estado<>'Reversada'
        """),
            {"deposito": id_original},
        ).scalar_one_or_none()
        == 1
    ):
        raise problema(
            409,
            "CANCELACION_EFECTIVO_VIGENTE",
            "Reverse primero la cancelación de crédito vinculada a este depósito.",
        )
    if original["TipoTransaccion"] == APORTE and _redencion_aprobada(
        conn, original["IdCuenta"]
    ):
        # La liquidación E6-09 fija MontoAportes con el saldo de ese momento.
        raise problema(
            409,
            "REVERSO_NO_SOPORTADO",
            "La cuenta ya tiene una liquidación de aportes aprobada.",
        )
    movimiento_caja = repo.movimiento_caja_de_transaccion(conn, id_original)
    transferencia = original["TipoTransaccion"] == TRANSFERENCIA
    if transferencia:
        if movimiento_caja is not None:
            raise problema(
                409,
                "TRANSACCION_INCONSISTENTE",
                "La transferencia tiene efectivo asociado.",
            )
        if datos.desglose is not None:
            raise problema(
                422,
                "REVERSO_TRANSFERENCIA_SIN_EFECTIVO",
                "La transferencia no admite piezas de Caja.",
            )
        esperados = {original["IdCuenta"]: "D", original["IdCuentaDestino"]: "C"}
    elif movimiento_caja is None:
        raise problema(
            409,
            "TRANSACCION_INCONSISTENTE",
            "La operación no tiene movimiento de caja.",
        )
    else:
        _validar_efectivo_fisico(conn, jornada, movimiento_caja, datos)
        service.verificar_efectivo_del_reverso(conn, jornada, movimiento_caja)
        ingreso = original["TipoTransaccion"] in INGRESOS
        if movimiento_caja["Monto"] != original["Monto"] or movimiento_caja[
            "Naturaleza"
        ] != ("I" if ingreso else "E"):
            raise problema(
                409,
                "TRANSACCION_INCONSISTENTE",
                "El efectivo no coincide con la operación.",
            )
        esperados = {original["IdCuenta"]: "C" if ingreso else "D"}
    movimientos = _movimientos(conn, id_original)
    if (
        len(movimientos) != len(esperados)
        or {m["IdCuenta"]: str(m["TipoMovimiento"]).strip() for m in movimientos}
        != esperados
        or any(m["Monto"] != original["Monto"] for m in movimientos)
    ):
        raise problema(
            409,
            "TRANSACCION_INCONSISTENTE",
            "El movimiento de cuenta no coincide con la operación.",
        )
    cobros = cobros_de(conn, original)
    exigir_saldo(conn, movimientos, cobros)
    return original, jornada, movimiento_caja, cobros


def exigir_saldo(
    conn: Connection, movimientos: list[repo.Fila], cobros: list[repo.Fila]
) -> None:
    abonos: dict[int, Decimal] = {}
    for cobro in cobros:
        cuenta = int(cobro["IdCuenta"])
        abonos[cuenta] = abonos.get(cuenta, Decimal(0)) + decimal(cobro["Monto"])
    try:
        service.verificar_cuentas_del_reverso(
            conn,
            movimientos,
            abonos_previos=abonos,
        )
    except HTTPException as exc:
        if (
            isinstance(exc.detail, dict)
            and exc.detail.get("code") == "FONDOS_INSUFICIENTES"
        ):
            raise problema(
                409,
                "SALDO_INSUFICIENTE_REVERSO",
                "El saldo disponible no cubre el reverso.",
            ) from None
        raise


def exigir_fecha_valor(
    conn: Connection, original: repo.Fila, valor: date, hoy: date
) -> None:
    """Entre el día contable de la operación y el vigente, y en un mes abierto."""
    dia = contabilidad.obtener_por_id(conn, int(original["IdFechaContable"]))
    if dia is None or not dia["fecha"] <= valor <= hoy:
        raise problema(
            422,
            "FECHA_VALOR_INVALIDA",
            "La fecha valor va desde el día de la operación hasta la fecha contable vigente.",
        )
    if not contabilidad.periodo_abierto(conn, valor):
        raise problema(
            409,
            "PERIODO_CONTABLE_NO_ABIERTO",
            "El mes de la fecha valor está cerrado. Use una fecha de un mes abierto.",
        )


def efectos_en_cuentas(
    conn: Connection, original: repo.Fila, cobros: list[repo.Fila]
) -> dict[int, Decimal]:
    """Lo que el reverso suma o resta al saldo de cada cuenta, con sus comisiones."""
    efectos: dict[int, Decimal] = {}
    for transaccion in (original, *cobros):
        for m in _movimientos(conn, transaccion["IdTransaccion"]):
            monto = decimal(m["Monto"])
            if str(m["TipoMovimiento"]).strip() == "C":
                monto = -monto
            cuenta = int(m["IdCuenta"])
            efectos[cuenta] = efectos.get(cuenta, Decimal(0)) + monto
    return efectos


def _ajustes_solicitados(
    conn: Connection, original: repo.Fila, cobros: list[repo.Fila], valor: date
) -> dict[str, str]:
    hoy = obtener_fecha_contable_actual(conn)["fecha"]
    exigir_fecha_valor(conn, original, valor, hoy)
    return _totales(
        intereses_ajuste.calcular(
            conn, efectos_en_cuentas(conn, original, cobros), valor
        )
    )


def _totales(ajustes: list[intereses_ajuste.Ajuste]) -> dict[str, str]:
    totales: dict[str, Decimal] = {}
    for a in ajustes:
        cuenta = str(a.id_cuenta)
        totales[cuenta] = totales.get(cuenta, Decimal(0)) + a.contabilizado
    return {cuenta: f"{total:.2f}" for cuenta, total in totales.items()}


def _corregir_intereses(
    conn: Connection,
    datos: PropuestaReverso,
    original: repo.Fila,
    cobros: list[repo.Fila],
    espejos: list[int],
    fecha: int,
    actor: int,
    instante: datetime,
) -> None:
    """Registra la fecha valor y la diferencia de interés de los días ya devengados."""
    if datos.fecha_valor is None:
        return
    dia = contabilidad.obtener_por_id(conn, fecha)
    if dia is None:
        raise service.transaccion_no_encontrada()
    exigir_fecha_valor(conn, original, datos.fecha_valor, dia["fecha"])
    ajustes = []
    if datos.fecha_valor < dia["fecha"]:
        repo.registrar_fecha_valor(conn, espejos, datos.fecha_valor)
        # El saldo de cada día ya sale corregido: no hay efecto por sumar.
        ajustes = intereses_ajuste.calcular(
            conn,
            dict.fromkeys(efectos_en_cuentas(conn, original, cobros), Decimal(0)),
            datos.fecha_valor,
        )
    if _totales(ajustes) != (datos.ajustes_interes or {}):
        raise problema(
            409,
            "SOLICITUD_DESACTUALIZADA",
            "Cambió el ajuste de interés; solicite de nuevo el reverso.",
        )
    intereses_ajuste.registrar(
        conn,
        ajustes,
        id_transaccion=espejos[0],
        id_fecha_contable=fecha,
        actor=actor,
        instante=instante,
    )


def _validar_efectivo_fisico(
    conn: Connection, jornada: int, movimiento: repo.Fila, datos: PropuestaReverso
) -> None:
    if not inventario.existe(conn, jornada):
        raise problema(
            409, "JORNADA_SIN_INVENTARIO", "La jornada carece de inventario trazable."
        )
    detalle = datos.desglose
    sin_denominaciones_repetidas(detalle)
    if detalle is None or monto_de_desglose(conn, detalle) != movimiento["Monto"]:
        raise problema(
            422,
            "DESGLOSE_REVERSO_INVALIDO",
            "Indique las piezas efectivas del reverso.",
        )
    if movimiento["Naturaleza"] == "I":
        inventario.validar_egreso(conn, jornada, detalle)


def _insertar_espejo(
    conn: Connection,
    original: repo.Fila,
    fecha: int,
    ahora: datetime,
    actor: int,
    agencia: str,
    ip: str,
    *,
    jornada: int | None,
) -> int:
    canal = int(original["IdCanal"])
    config = configuracion_canal(
        conn,
        original["TipoTransaccion"],
        canal,
        "VENT" if jornada is not None else "SIS",
        sin_jornada=jornada is None,
        prefijo_sis=PREFIJO_COBRO,
        reverso=True,
    )
    comprobante = (
        reservar_comprobante_ventanilla(conn, agencia, canal, config.prefijo)
        if jornada is not None
        else None
    )
    numero = numerar_transaccion(
        conn, ahora, config.prefijo, config.procesamiento, comprobante
    )
    pais = conn.scalar(
        text(
            "SELECT CodigoPaisOrigen FROM Transacciones.Transaccion WHERE IdTransaccion=:id"
        ),
        {"id": original["IdTransaccion"]},
    )
    return repo.insertar_transaccion(
        conn,
        {
            "numero_comprobante": numero.numero_comprobante,
            "secuencial": numero.secuencial,
            "registro_unico": token_hex(6).upper(),
            "numero_autorizacion": numero.numero_autorizacion,
            "codigo_procesamiento": numero.codigo_procesamiento,
            "stan": numero.stan,
            "rrn": numero.rrn,
            "mti": "0400",
            "tipo_operacion": "Reverso",
            "tipo_transaccion": original["TipoTransaccion"],
            "id_cuenta": original["IdCuenta"],
            "id_cuenta_destino": original["IdCuentaDestino"],
            "id_canal": canal,
            "id_agencia": agencia,
            "id_jornada": jornada,
            "id_relacionada": original["IdTransaccion"],
            "monto": original["Monto"],
            "codigo_pais": pais,
            "codigo_respuesta": "00",
            "ip": ip,
            "estado": "Completada",
            "creado_por": actor,
            "id_fecha_contable": fecha,
            "fecha_hora": ahora,
        },
    )


def _invertir_partidas(
    conn: Connection, original: int, espejo: int, fecha: int, actor: int
) -> int:
    for movimiento in _movimientos(conn, original):
        repo.aplicar_movimiento_cuenta(
            conn,
            espejo,
            movimiento["IdCuenta"],
            OPUESTO[str(movimiento["TipoMovimiento"]).strip()],
            movimiento["RolCuenta"],
            decimal(movimiento["Monto"]),
            fecha,
        )
    return reversar_asientos_transaccion(
        conn, original, espejo, f"Reverso de transacción {original}", actor=actor
    )[0]


def _confirmar_estado_original(conn: Connection, id_original: int) -> None:
    if repo.marcar_reversada(conn, id_original):
        return
    original = repo.obtener_transaccion(conn, id_original, bloquear=True)
    if original is None or original["Estado"] != "Reversada":
        raise problema(
            409, "TRANSACCION_INCONSISTENTE", "La original no quedó reversada."
        )


def _detalle_aprobador(
    conn: Connection, original: repo.Fila, datos: PropuestaReverso
) -> dict[str, Any]:
    """Lo que el aprobador revisa en la ficha E0-08 (`despues`), además del estado.

    Motivo, operación original y piezas de Caja: ninguno identifica al cliente (sin
    cuenta, nombres ni documento). Los montos van como texto: el JSON de la solicitud
    no admite Decimal y así se conservan los dos decimales."""
    piezas = None
    if datos.desglose is not None:
        valores = caja.valores_denominaciones(
            conn, [d.id_denominacion for d in datos.desglose]
        )
        piezas = [
            {
                "idDenominacion": d.id_denominacion,
                "valor": f"{decimal(valores[d.id_denominacion]):.2f}",
                "cantidad": d.cantidad,
            }
            for d in datos.desglose
        ]
    return {
        "motivo": datos.motivo,
        **({"codigoMotivo": datos.codigo_motivo} if datos.codigo_motivo else {}),
        "tipoTransaccion": original["TipoTransaccion"],
        "numeroComprobante": str(original["NumeroComprobante"] or "").strip() or None,
        "monto": f"{decimal(original['Monto']):.2f}",
        "desglose": piezas,
        **(
            {
                "fechaValor": datos.fecha_valor.isoformat(),
                "ajusteInteres": f"{sum(map(Decimal, (datos.ajustes_interes or {}).values()), Decimal(0)):.2f}",
            }
            if datos.fecha_valor
            else {}
        ),
    }


class Reverso:
    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        # E0-08 verifica la huella. La disponibilidad se revalida bajo bloqueo.
        return objetivo.id

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        datos = PropuestaReverso.model_validate(contenido)
        original, jornada, _, cobros = _validar_reverso(conn, objetivo, datos)
        if datos.fecha_valor is not None:
            datos.ajustes_interes = _ajustes_solicitados(
                conn, original, cobros, datos.fecha_valor
            )
            contenido = {**contenido, "ajustesInteres": datos.ajustes_interes}
        if datos.codigo_motivo is not None:
            datos.motivo = nombre_vigente(conn, hoy, datos.codigo_motivo)
            contenido = {**contenido, "motivo": datos.motivo}
        return Plan(
            contenido,
            {"estado": "Completada"},
            {
                "estado": "Reversada",
                "jornadaSolicitante": jornada,
                **_detalle_aprobador(conn, original, datos),
            },
            objetivo.id,
        )

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        # D10: la bandera se comprobó al solicitar y se vuelve a comprobar al ejecutar,
        # dentro de la transacción y antes de cualquier efecto. Apagada, la solicitud
        # queda Fallida (404 definitivo); una ya aplicada se recupera por su comprobante
        # sin llegar aquí.
        verificar_funcion(conn, FUNCION, ahora_ecuador().date(), objetivo.agencia)
        exigir_control_denominaciones(conn)
        datos = PropuestaReverso.model_validate(contenido)
        actor = identidad.vigente(solicitante, datos.organizacion)
        actor.alcance(objetivo.agencia)
        if actor.id_interno != datos.id_solicitante or objetivo.agencia is None:
            raise problema(
                403, "SIN_PERMISO", "El solicitante ya no tiene el vínculo vigente."
            )
        original, jornada, movimiento, cobros = _validar_reverso(conn, objetivo, datos)
        cuenta_activada = _cuenta_activada(conn, original)
        ahora = ahora_ecuador()
        fecha = fijar_fecha_contable(conn, ahora)
        if not bloquear_numeracion(conn):
            raise problema(
                503, "NUMERACION_NO_DISPONIBLE", "No se pudo reservar la numeración."
            )
        espejo = _insertar_espejo(
            conn,
            original,
            fecha,
            ahora,
            actor.id_interno,
            objetivo.agencia,
            datos.ip,
            jornada=jornada,
        )
        repo.vincular_solicitud(conn, espejo, id_solicitud)
        repo.registrar_motivo_reverso(conn, espejo, datos.motivo)
        espejos = [espejo]
        for cobro in cobros:
            devolucion = _insertar_espejo(
                conn,
                cobro,
                fecha,
                ahora,
                actor.id_interno,
                objetivo.agencia,
                datos.ip,
                jornada=None,
            )
            espejos.append(devolucion)
            _invertir_partidas(
                conn, cobro["IdTransaccion"], devolucion, fecha, actor.id_interno
            )
            _confirmar_estado_original(conn, cobro["IdTransaccion"])
        asiento = _invertir_partidas(
            conn, original["IdTransaccion"], espejo, fecha, actor.id_interno
        )
        if movimiento is not None:
            cod, naturaleza = (
                ("REVERSO_DEPOSITO", "E")
                if original["TipoTransaccion"] in INGRESOS
                else ("REVERSO_RETIRO", "I")
            )
            id_tipo = repo.id_tipo_movimiento_caja(conn, cod, naturaleza)
            if id_tipo is None:
                raise problema(
                    503,
                    "CONFIGURACION_INCOMPLETA",
                    "Falta el movimiento de caja del reverso.",
                )
            repo.insertar_movimiento_caja(
                conn,
                espejo,
                jornada,
                objetivo.agencia,
                id_tipo,
                movimiento["Monto"],
                f"Reverso de la transacción {objetivo.id}. Solicitud {id_solicitud}.",
                asiento,
                fecha,
                desglose_json(datos.desglose) if datos.desglose else None,
            )
        _confirmar_estado_original(conn, original["IdTransaccion"])
        # Antes de restaurar la apertura: después la cuenta ya no figura activa.
        _corregir_intereses(
            conn, datos, original, cobros, espejos, fecha, actor.id_interno, ahora
        )
        if cuenta_activada is not None:
            _restaurar_apertura(conn, cuenta_activada, actor.id_interno)
        if original["TipoTransaccion"] == APORTE:
            libro.anular(conn, original["IdTransaccion"], espejo)
        # TRX_REVERSO_APLICADO identifica a quien aprueba. La regla E8-09
        # REVERSOS_CAJERO_DIA cuenta este evento por el operador que lo pidió.
        encolar(
            conn,
            EVENTO_OPERADOR,
            actor,
            id_solicitud,
            objetivo.agencia,
            ContextoAuditoria(
                origen=datos.ip, canal="VENT", agencia_actor=objetivo.agencia
            ),
            {
                "fechaValor": datos.fecha_valor.isoformat(),
                "ajustesInteres": datos.ajustes_interes,
            }
            if datos.fecha_valor
            else None,
            tabla="Transacciones.Transaccion",
            objetivo=objetivo.id,
        )


OPERACION = Operacion(
    CODIGO,
    OBJETIVO,
    "cooperativa",
    frozenset({"CAJERO", "SUPERVISOR"}),
    "trx-aprobar-reverso",
    Reverso(),
    tabla_auditada="Transacciones.Transaccion",
    evento_ejecucion="TRX_REVERSO_APLICADO",
    solicitud_directa=False,
    permiso_ejecucion="trx-reversar",
    aplicar_diferido=True,
    evento_solicitud="TRX_REVERSO_SOLICITADO",
)
