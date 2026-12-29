"""Redención aprobada con abono a una cuenta de ahorro del mismo titular."""

from secrets import token_hex
from typing import Annotated

from pydantic import ConfigDict, Field
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.core.security.operador import RegistroAuditado
from app.modules.aprobaciones.congelacion import congelar
from app.modules.contabilidad import repository as contabilidad_repo
from app.modules.contabilidad.asientos import (
    ErrorContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.cuentas import aportes
from app.modules.organizacion import actividades
from app.modules.transacciones import idempotencia, nucleo, repository
from app.modules.transacciones.contabilidad_ventanilla import configuracion_canal
from app.modules.transacciones.numeracion import (
    bloquear_numeracion,
    numerar_transaccion,
)

TIPO = "Redencion_Certificado"
PLANTILLA = "APORTE_REDENCION_AHORRO"


class RedimirEnAhorro(CamelModel):
    model_config = ConfigDict(extra="forbid")
    id_cuenta_destino: Annotated[int, Field(strict=True, gt=0, le=2147483647)]


class RedencionPagada(CamelModel):
    numero_comprobante: str
    monto: str


def _destino(conn: Connection, id_cuenta: int, titular: int, agencia: str) -> int:
    subproducto = conn.execute(
        text("""
            SELECT c.IdSubProducto
            FROM Cuentas.Cuenta c WITH (UPDLOCK,HOLDLOCK)
            JOIN ProductosFinancieros.SubProducto s WITH (HOLDLOCK) ON s.IdSubProducto=c.IdSubProducto
            JOIN ProductosFinancieros.Producto p WITH (HOLDLOCK) ON p.IdProducto=s.IdProducto
            WHERE c.IdCuenta=:cuenta AND c.IdCliente=:titular AND c.IdAgencia=:agencia
              AND c.Estado='Activa' AND p.TipoCuenta='Ahorro'
              AND p.Estado='A' AND p.EstadoProducto='Activo'
              AND s.Estado='A' AND s.EstadoSubProducto='Activo'
        """),
        {"cuenta": id_cuenta, "titular": titular, "agencia": agencia},
    ).scalar_one_or_none()
    if subproducto is None:
        raise problema(
            422,
            "CUENTA_DESTINO_INVALIDA",
            "Seleccione una cuenta de ahorro activa del titular en la agencia.",
        )
    return int(subproducto)


def _registro_unico(conn: Connection, clave: str) -> str:
    for _ in range(5):
        valor = token_hex(6).upper()
        if valor != clave and repository.buscar_por_registro_unico(conn, valor) is None:
            return valor
    raise problema(
        503, "NUMERACION_NO_DISPONIBLE", "No se pudo emitir el registro institucional."
    )


def pagar_en_ahorro(
    conn: Connection,
    id_cuenta: int,
    destino: int,
    agencia: str,
    actor: int,
    clave: str,
    ip: str,
    auditoria: RegistroAuditado,
) -> RedencionPagada:
    canal = conn.execute(
        text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='SIS' AND Estado='A'"),
    ).scalar_one_or_none()
    if canal is None:
        raise problema(
            503, "CANAL_NO_DISPONIBLE", "El canal interno no está configurado."
        )
    configuracion = configuracion_canal(conn, TIPO, canal, "SIS", sin_jornada=True)
    if configuracion.asiento != PLANTILLA or configuracion.movimiento:
        raise problema(
            503,
            "CONFIGURACION_INCOMPLETA",
            "La redención a ahorro tiene un catálogo inválido.",
        )
    huella = congelar(
        {"tipo": TIPO, "cuenta": id_cuenta, "destino": destino, "agencia": agencia}
    ).huella
    anterior = repository.buscar_por_clave(conn, canal, clave)
    if anterior is not None:
        if (
            anterior["TipoTransaccion"] != TIPO
            or anterior["IdCuenta"] != id_cuenta
            or str(anterior["IdAgencia"]).strip() != agencia
        ):
            raise idempotencia.reutilizada()
        resultado = idempotencia.recuperar(conn, anterior["IdTransaccion"], huella)
        if resultado is None:
            raise idempotencia.reutilizada()
        return RedencionPagada.model_validate_json(resultado)

    reloj = nucleo.reloj(conn)
    id_fecha = nucleo.fijar_fecha_contable(conn, reloj)
    fila_fecha = contabilidad_repo.obtener_por_id(conn, id_fecha)
    if fila_fecha is None:
        raise problema(409, "FECHA_CONTABLE_NO_CONFIGURADA", "Falta la fecha contable.")
    fecha = fila_fecha["fecha"]
    pago = aportes.preparar_pago(conn, id_cuenta, agencia, fecha)
    subproducto_destino = _destino(conn, destino, pago.cliente, agencia)
    actividades.verificar(
        conn,
        agencia,
        TIPO,
        lambda: actividades.subproducto_de_cuenta(conn, id_cuenta),
    )
    nucleo.verificar_operable(conn, destino, "C", "SIS")
    if nucleo.tipo_configurado(conn, TIPO)["Naturaleza"] != "D":
        raise problema(
            503,
            "CONFIGURACION_INCOMPLETA",
            "La naturaleza de la redención es inválida.",
        )
    if not bloquear_numeracion(conn):
        raise problema(
            503, "NUMERACION_NO_DISPONIBLE", "No se pudo reservar el consecutivo."
        )
    numero = numerar_transaccion(
        conn, reloj, configuracion.prefijo, configuracion.procesamiento
    )
    id_transaccion = repository.insertar_transaccion(
        conn,
        {
            "numero_comprobante": numero.numero_comprobante,
            "secuencial": numero.secuencial,
            "registro_unico": _registro_unico(conn, clave),
            "numero_autorizacion": numero.numero_autorizacion,
            "mti": "0200",
            "codigo_procesamiento": numero.codigo_procesamiento,
            "stan": numero.stan,
            "rrn": numero.rrn,
            "tipo_operacion": "Normal",
            "tipo_transaccion": TIPO,
            "id_cuenta": id_cuenta,
            "id_cuenta_destino": destino,
            "id_canal": canal,
            "id_agencia": agencia,
            "id_relacionada": None,
            "id_jornada": None,
            "monto": pago.monto,
            "codigo_respuesta": "00",
            "estado": "Completada",
            "creado_por": actor,
            "id_fecha_contable": id_fecha,
            "fecha_hora": reloj,
            "codigo_pais": "ECU",
            "ip": ip,
        },
    )
    repository.vincular_clave(conn, id_transaccion, clave)
    repository.aplicar_movimiento_cuenta(
        conn, id_transaccion, id_cuenta, "D", "Origen", pago.monto, id_fecha
    )
    repository.aplicar_movimiento_cuenta(
        conn, id_transaccion, destino, "C", "Destino", pago.monto, id_fecha
    )
    try:
        generar_asiento(
            conn,
            OperacionContable(
                codigo_plantilla=PLANTILLA,
                clave_evento=f"TRX:{id_transaccion}:{PLANTILLA}",
                id_agencia=agencia,
                id_fecha_contable=id_fecha,
                id_usuario=actor,
                fecha_hora=reloj,
                importes={"PRINCIPAL": pago.monto},
                id_transaccion=id_transaccion,
                cuentas_por_rol={
                    ("PRODUCTO", "CAPITAL"): cuenta_contable(
                        conn, pago.subproducto, "CAPITAL", fecha
                    ),
                    ("CONTRAPRODUCTO", "CAPITAL"): cuenta_contable(
                        conn, subproducto_destino, "CAPITAL", fecha
                    ),
                },
            ),
        )
    except ErrorContable as error:
        raise problema(
            409,
            "CONTABILIZACION_REDENCION_RECHAZADA",
            "No se pudo contabilizar la redención.",
        ) from error
    aportes.confirmar_pago(conn, pago, id_transaccion)
    auditoria.confirmar(
        conn,
        id_objetivo=str(id_transaccion),
        cambios={"idRedencion": pago.redencion, "montoPagado": str(pago.monto)},
    )
    resultado = RedencionPagada(
        numero_comprobante=numero.numero_comprobante, monto=str(pago.monto)
    )
    idempotencia.guardar(conn, id_transaccion, huella, resultado.model_dump_json())
    return resultado
