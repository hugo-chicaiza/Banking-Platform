"""Debit and journal commission charges on the monetary operation connection."""

from datetime import date
from decimal import Decimal
from secrets import token_hex

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.operador import encolar_evento
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.contabilidad.repository import (
    obtener_lineas_plantilla,
    obtener_plantilla,
    obtener_por_id,
)
from app.modules.parametros.schemas import CobroComision
from app.modules.transacciones import impuesto_comision, repository
from app.modules.transacciones.dependencias import DatosAsiento
from app.modules.transacciones.numeracion import numerar_transaccion

TIPO_COBRO = "Cobro_Comision"
PREFIJO_COBRO = "COM"
_EVENTO_COMISION = {False: "TRX_COMISION_COBRADA", True: "TRX_COMISION_EXONERADA"}


def registrar(
    conn: Connection,
    id_principal: int,
    cobros: list[CobroComision],
    *,
    destino: bool = False,
) -> None:
    for cobro in cobros:
        id_cobro = (
            _debitar(conn, id_principal, cobro, destino=destino)
            if cobro.monto_cobrar > 0
            else None
        )
        if id_cobro is None and cobro.id_exoneracion is None:
            continue
        exonerada = id_cobro is None
        conn.execute(
            text("""
                INSERT Transacciones.TransaccionComision (
                    IdTransaccion, IdComision, MontoAplicado, Exonerada,
                    MotivoExoneracion, IdExoneracion, IdTransaccionCobro
                )
                VALUES (:principal, :comision, :monto, :exonerada, :motivo, :regla, :cobro)
                """),
            {
                "principal": id_principal,
                "comision": cobro.id_comision,
                "monto": cobro.monto_cobrar,
                "exonerada": exonerada,
                "motivo": "Exoneracion vigente" if exonerada else None,
                "regla": cobro.id_exoneracion,
                "cobro": id_cobro,
            },
        )
        impuesto_comision.persistir(conn, id_principal, cobro)
        _auditar(conn, id_principal, cobro, id_cobro)


def _auditar(
    conn: Connection, id_principal: int, cobro: CobroComision, id_cobro: int | None
) -> None:
    """E7-05: el cálculo es automático; el evento apunta a la operación que lo causó.

    La sesión del operador está en el evento de esa operación, con la misma correlación.
    """
    agencia = conn.execute(
        text("SELECT IdAgencia FROM Transacciones.Transaccion WHERE IdTransaccion=:id"),
        {"id": id_principal},
    ).scalar_one()
    exonerada = id_cobro is None
    encolar_evento(
        conn,
        codigo=_EVENTO_COMISION[exonerada],
        sujeto="motor-comisiones",
        organizacion=None,
        roles=[],
        agencia=agencia.strip() if agencia else None,
        sesion="",
        origen="",
        canal="API",
        tabla="Transacciones.Transaccion",
        id_objetivo=str(id_principal),
        descripcion="Comisión exonerada." if exonerada else "Comisión cobrada.",
        cambios={
            "idComision": cobro.id_comision,
            "montoBase": f"{cobro.monto_base:.2f}",
            "montoCobrado": f"{cobro.monto_cobrar:.2f}",
            "idExoneracion": cobro.id_exoneracion,
            "idTransaccionCobro": id_cobro,
            **(
                {"impuesto": cobro.impuesto.model_dump(mode="json", by_alias=True)}
                if cobro.impuesto
                else {}
            ),
        },
    )


def _exigir_plantilla_con_impuesto(conn: Connection, codigo: str, fecha: date) -> None:
    """El motor ignora un importe sin línea: se debitaría un impuesto sin contabilizar."""
    plantilla = obtener_plantilla(conn, codigo, fecha)
    lineas = (
        obtener_lineas_plantilla(conn, plantilla["IdPlantillaAsiento"])
        if plantilla
        else []
    )
    lados = {
        linea["TipoMovimiento"]
        for linea in lineas
        if linea["ComponenteImporte"] == impuesto_comision.COMPONENTE
    }
    if lados != {"DEBITO", "CREDITO"}:
        raise impuesto_comision.no_configurado(
            "La plantilla de la comisión no contabiliza el impuesto."
        )


def _debitar(
    conn: Connection, id_principal: int, cobro: CobroComision, *, destino: bool = False
) -> int:
    fila = (
        conn.execute(
            text("""
            SELECT c.IdCuenta,sis.IdCanal,t.IdAgencia,t.CodigoPaisOrigen,t.DireccionIP,
                   t.CreadoPor,t.IdFechaContable,t.FechaHoraSistema,c.IdSubProducto,
                   r.IdCuentaContableIngreso, cfg.CodigoProcesamiento, cfg.CodigoTipoAsiento
            FROM Transacciones.Transaccion t
            JOIN Cuentas.Cuenta c ON c.IdCuenta=CASE WHEN :destino=1 THEN t.IdCuentaDestino ELSE t.IdCuenta END
            JOIN Transacciones.Comisiones r WITH (HOLDLOCK) ON r.IdComision=:comision
            JOIN Transacciones.CategoriaServicio cat WITH (HOLDLOCK)
                ON cat.Codigo=r.Categoria AND cat.PermiteCobro=1
            JOIN Canal.Canal sis WITH (HOLDLOCK)
                ON sis.CodigoCanal='SIS' AND sis.Estado='A' AND sis.RequiereJornadaCaja=0
            JOIN Transacciones.TipoTransaccionCanal cfg WITH (HOLDLOCK)
                ON cfg.IdCanal=sis.IdCanal AND cfg.CodigoTipo=:tipo AND cfg.Permitido=1
            JOIN Transacciones.TipoTransaccion tt WITH (HOLDLOCK)
                ON tt.CodigoTipo=cfg.CodigoTipo AND tt.Estado='A'
               AND tt.Naturaleza='D' AND tt.AfectaSaldo=1
            WHERE t.IdTransaccion=:principal
              AND (:destino=0 OR t.TipoTransaccion='Transferencia_Enviada')
            """),
            {
                "principal": id_principal,
                "comision": cobro.id_comision,
                "tipo": TIPO_COBRO,
                "destino": int(destino),
            },
        )
        .mappings()
        .one_or_none()
    )
    if fila is None or fila["IdCuentaContableIngreso"] is None:
        raise problema(
            503, "COMISION_NO_CONFIGURADA", "Falta configurar el cobro de comision."
        )

    fecha_hora = fila["FechaHoraSistema"]
    id_fecha = fila["IdFechaContable"]
    agencia = fila["IdAgencia"].strip()
    calendario = obtener_por_id(conn, id_fecha)
    if calendario is None:
        raise problema(409, "FECHA_CONTABLE_NO_CONFIGURADA", "Falta la fecha contable.")
    capital = cuenta_contable(
        conn, fila["IdSubProducto"], "CAPITAL", calendario["fecha"]
    )
    # The parent already holds the shared numbering lock in this transaction.
    numero = numerar_transaccion(
        conn, fecha_hora, PREFIJO_COBRO, fila["CodigoProcesamiento"]
    )
    monto: Decimal = cobro.monto_cobrar
    impuesto = cobro.impuesto.monto if cobro.impuesto else Decimal(0)

    def registrar_cobro() -> tuple[int, int]:
        id_cobro = repository.insertar_transaccion(
            conn,
            {
                "numero_comprobante": numero.numero_comprobante,
                "secuencial": numero.secuencial,
                "registro_unico": token_hex(6).upper(),
                "numero_autorizacion": numero.numero_autorizacion,
                "codigo_procesamiento": numero.codigo_procesamiento,
                "stan": numero.stan,
                "rrn": numero.rrn,
                "mti": "0200",
                "tipo_operacion": "Normal",
                "tipo_transaccion": TIPO_COBRO,
                "id_cuenta": fila["IdCuenta"],
                "id_cuenta_destino": None,
                "id_canal": fila["IdCanal"],
                "id_agencia": agencia,
                "id_jornada": None,
                "id_relacionada": id_principal,
                "monto": monto,
                "codigo_pais": fila["CodigoPaisOrigen"],
                "codigo_respuesta": "00",
                "ip": fila["DireccionIP"],
                "estado": "Completada",
                "creado_por": fila["CreadoPor"],
                "id_fecha_contable": id_fecha,
                "fecha_hora": fecha_hora,
            },
        )
        return id_cobro, id_fecha

    plantilla = fila["CodigoTipoAsiento"]
    if impuesto > 0:
        _exigir_plantilla_con_impuesto(conn, plantilla, calendario["fecha"])

    def contabilizar(datos: DatosAsiento) -> int:
        try:
            return generar_asiento(
                conn,
                OperacionContable(
                    plantilla,
                    f"{plantilla}:{datos.id_transaccion}",
                    agencia,
                    id_fecha,
                    fila["CreadoPor"],
                    fecha_hora,
                    {
                        "COMISION": monto - impuesto,
                        impuesto_comision.COMPONENTE: impuesto,
                    },
                    id_transaccion=datos.id_transaccion,
                    cuentas_por_rol={
                        ("PRODUCTO", "CAPITAL"): capital,
                        ("COMISION", None): fila["IdCuentaContableIngreso"],
                    },
                ),
            )
        except ErrorContable as error:
            raise problema(
                409,
                "CONTABILIZACION_COMISION_RECHAZADA",
                "No se pudo contabilizar la comision.",
            ) from error

    # Import local: el núcleo también registra los cobros de la operación padre.
    # El cobro corre dentro de la transacción de su operación (misma idempotencia,
    # auditoría y bloqueos), así que usa solo la fase de registro del núcleo.
    from app.modules.transacciones.nucleo import ContextoRegistro, registrar_operacion

    return registrar_operacion(
        conn,
        TIPO_COBRO,
        fila["IdCanal"],
        fila["IdCuenta"],
        monto,
        ContextoRegistro(
            deps=None,
            agencia=agencia,
            naturaleza="D",
            cobros=[],
            comision=Decimal(0),
            registrar=registrar_cobro,
            registrar_efectivo=lambda _trx, _fecha, _asiento: None,
            finalizar=lambda trx: trx,
            contabilizar=contabilizar,
        ),
    )
