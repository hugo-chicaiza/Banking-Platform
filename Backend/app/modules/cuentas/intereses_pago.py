"""Capitalización de los intereses ya devengados, en el canal interno SIS."""

from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from secrets import token_hex

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.operador import encolar_evento
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    cuenta_imputable_ordinaria,
    generar_asiento,
)
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.cuentas import intereses_repository as repo
from app.modules.parametros.general import valor
from app.modules.transacciones import nucleo
from app.modules.transacciones import repository as tx
from app.modules.transacciones.contabilidad_ventanilla import configuracion_canal
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
)

TIPO = "Pago_Interes"
PLANTILLA = "CUENTAS_INTERES_CAPITALIZACION"
CERO = Decimal("0.00")


def centavos(monto: Decimal) -> Decimal:
    return monto.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def asiento_verificado(
    conn: Connection,
    operacion: OperacionContable,
    esperado: dict[tuple[str, int], Decimal],
) -> int:
    try:
        asiento = generar_asiento(conn, operacion)
    except ErrorContable as error:
        raise problema(
            409,
            "INTERES_ASIENTO_INVALIDO",
            "Revise la configuración contable de intereses.",
        ) from error
    lineas: dict[tuple[str, int], Decimal] = defaultdict(Decimal)
    for linea in contabilidad.movimientos_asiento(conn, asiento):
        lineas[linea["tipo_movimiento"], linea["id_cuenta_contable"]] += linea["monto"]
    if dict(lineas) != esperado:
        raise problema(
            409,
            "INTERES_ASIENTO_INVALIDO",
            "La plantilla no refleja la operación de intereses.",
        )
    return asiento


def auxiliar_fiscal(conn: Connection) -> int:
    id_cuenta = conn.execute(
        text(
            "SELECT IdCuentaContable FROM Contabilidad.CuentasContables WHERE CodigoCuenta='250405'"
        )
    ).scalar_one_or_none()
    if id_cuenta is None or not cuenta_imputable_ordinaria(
        contabilidad.cuenta_para_plantilla(conn, id_cuenta)
    ):
        raise problema(
            409,
            "INTERES_AUXILIAR_FISCAL_INVALIDO",
            "Falta un auxiliar fiscal imputable para intereses.",
        )
    return id_cuenta


def _credito(
    conn: Connection,
    cuenta,
    monto: Decimal,
    id_fecha: int,
    actor: int,
    instante,
    ip: str | None,
) -> tuple[int, int]:
    canal = conn.execute(
        text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='SIS' AND Estado='A'")
    ).scalar_one_or_none()
    if canal is None:
        raise problema(
            503, "CANAL_NO_DISPONIBLE", "El canal interno no está configurado."
        )
    cfg = configuracion_canal(conn, TIPO, canal, "SIS", sin_jornada=True)
    tipo = nucleo.tipo_configurado(conn, TIPO)
    if (
        cfg.asiento != PLANTILLA
        or cfg.movimiento
        or tipo["Naturaleza"] != "C"
        or not tipo["AfectaSaldo"]
    ):
        raise problema(
            503,
            "CONFIGURACION_INCOMPLETA",
            "El catálogo de pago de intereses es inválido.",
        )
    if not bloquear_numeracion(conn):
        raise problema(
            503, "NUMERACION_NO_DISPONIBLE", "No se pudo reservar el consecutivo."
        )
    numero = numerar_transaccion(conn, instante, cfg.prefijo, cfg.procesamiento)
    for _ in range(5):
        registro = token_hex(6).upper()
        if tx.buscar_por_registro_unico(conn, registro) is None:
            break
    else:
        raise problema(
            503,
            "NUMERACION_NO_DISPONIBLE",
            "No se pudo emitir el registro institucional.",
        )
    transaccion = tx.insertar_transaccion(
        conn,
        {
            "numero_comprobante": numero.numero_comprobante,
            "secuencial": numero.secuencial,
            "registro_unico": registro,
            "numero_autorizacion": numero.numero_autorizacion,
            "mti": "0200",
            "codigo_procesamiento": numero.codigo_procesamiento,
            "stan": numero.stan,
            "rrn": numero.rrn,
            "tipo_operacion": "Normal",
            "tipo_transaccion": TIPO,
            "id_cuenta": cuenta.IdCuenta,
            "id_cuenta_destino": None,
            "id_canal": canal,
            "id_agencia": cuenta.Agencia,
            "id_relacionada": None,
            "id_jornada": None,
            "monto": monto,
            "codigo_respuesta": "00",
            "estado": "Completada",
            "creado_por": actor,
            "id_fecha_contable": id_fecha,
            "fecha_hora": instante,
            "codigo_pais": "ECU",
            "ip": ip,
        },
    )
    return transaccion, canal


def retencion_para(
    conn: Connection, fecha: date, agencia: str, bruto: Decimal
) -> Decimal:
    tasa = Decimal(str(valor(conn, "CTA_INTERES_RETENCION_PORCENTAJE", fecha, agencia)))
    if not tasa.is_finite() or not 0 <= tasa <= 100:
        raise problema(
            409,
            "INTERES_RETENCION_INVALIDA",
            "Revise la tasa de retención de intereses.",
        )
    return centavos(bruto * tasa / 100)


def capitalizar(
    conn: Connection,
    cuenta,
    corte: date,
    fecha_contable: date,
    id_fecha: int,
    actor: int,
    ip: str | None,
    pasivos: dict[int, Decimal],
    *,
    retencion_aprobada: Decimal | None = None,
    usuario: Usuario | None = None,
) -> Decimal:
    if not conn.in_transaction():
        raise RuntimeError("La capitalización requiere una transacción activa.")
    bruto = sum(pasivos.values(), CERO)
    if not bruto:
        return CERO
    if cuenta.Estado not in ("Activa", "Inactiva", "Bloqueada"):
        raise problema(
            409,
            "INTERES_CUENTA_NO_OPERABLE",
            "La cuenta no puede recibir la capitalización.",
        )
    retencion = retencion_para(conn, fecha_contable, cuenta.Agencia, bruto)
    if retencion_aprobada is not None and retencion != retencion_aprobada:
        raise problema(
            409,
            "SOLICITUD_DESACTUALIZADA",
            "Cambió la retención de intereses aprobada.",
        )
    neto = bruto - retencion
    esperado = {("DEBITO", pasivo): monto for pasivo, monto in pasivos.items()}
    cuentas = {}
    if neto:
        capital = cuenta_contable(conn, cuenta.IdSubProducto, "CAPITAL", fecha_contable)
        cuentas["PRODUCTO", "CAPITAL"] = capital
        esperado["CREDITO", capital] = neto
    if retencion:
        fiscal = auxiliar_fiscal(conn)
        esperado["CREDITO", fiscal] = (
            esperado.get(("CREDITO", fiscal), CERO) + retencion
        )
    instante = nucleo.reloj(conn)

    def contabilizar(datos: nucleo.DatosAsiento | None = None) -> int:
        return asiento_verificado(
            conn,
            OperacionContable(
                codigo_plantilla=PLANTILLA,
                clave_evento=f"CTA-INTERES-PAGO:{cuenta.IdCuenta}:{corte.isoformat()}",
                id_agencia=cuenta.Agencia,
                id_fecha_contable=id_fecha,
                id_usuario=actor,
                fecha_hora=instante,
                importes={"INTERES": bruto, "NETO": neto, "RETENCION": retencion},
                id_transaccion=datos.id_transaccion if datos is not None else None,
                cuentas_por_rol=cuentas,
                distribuciones={("PRODUCTO", "INTERES_POR_PAGAR", "INTERES"): pasivos},
            ),
            esperado,
        )

    transaccion = None
    if neto:
        transaccion, _ = _credito(conn, cuenta, neto, id_fecha, actor, instante, ip)
        asiento = nucleo.aplicar_movimientos(
            conn,
            None,
            nucleo.DatosAsiento(
                id_transaccion=transaccion,
                tipo_transaccion=TIPO,
                tipo_operacion="Normal",
                monto=neto,
                id_agencia=cuenta.Agencia,
                id_fecha_contable=id_fecha,
            ),
            id_cuenta=cuenta.IdCuenta,
            naturaleza="C",
            cobros=None,
            comision=CERO,
            contabilizar=contabilizar,
        )
    else:
        asiento = contabilizar()
    id_pago = repo.guardar_pago(
        conn, cuenta.IdCuenta, corte, id_fecha, transaccion, asiento, retencion, pasivos
    )
    encolar_evento(
        conn,
        codigo="CTA_INTERES_PAGADO",
        sujeto=usuario.id_usuario if usuario else "motor-contable",
        organizacion=usuario.id_organizacion if usuario else None,
        roles=list(usuario.roles) if usuario else [],
        agencia=cuenta.Agencia,
        sesion=usuario.id_sesion if usuario else "",
        origen=ip or "",
        canal="SIS",
        tabla="Cuentas.InteresCapitalizacion",
        id_objetivo=str(id_pago),
        descripcion="Se pagaron intereses de ahorro.",
        id_interno=actor,
        cambios={
            "idUsuarioInterno": actor,
            "idCuenta": cuenta.IdCuenta,
            "fechaCorte": corte.isoformat(),
            "idFechaContable": id_fecha,
            "idAsiento": asiento,
            "idTransaccion": transaccion,
            "bruto": str(bruto),
            "retencion": str(retencion),
            "neto": str(neto),
        },
    )
    return neto
