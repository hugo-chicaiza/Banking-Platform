"""Cobro de una cuota exigible por cr?dito y d?a con consentimiento vigente."""

from datetime import date
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import Connection, text

from app.core.database.db import get_engine
from app.core.security.auth import Usuario
from app.core.security.operador import encolar_evento
from app.core.tareas.ejecutor import Conteo, TareaRechazada
from app.modules.clientes import repository as clientes_repo
from app.modules.contabilidad.service import obtener_fecha_contable_actual
from app.modules.creditos import pagos
from app.modules.parametros.general import valor_vigente
from app.modules.transacciones.repository import saldo_disponible

CODIGO = "CRE_DEBITO_AUTOMATICO"
SIN_FONDOS = "CRE_DEBITO_SIN_FONDOS"
PARAMETRO_PARCIAL = "CRE_DEBITO_AUTOMATICO_PARCIAL"


def _parcial_habilitado(conn: Connection, fecha: date) -> bool:
    try:
        _, valor = valor_vigente(conn, PARAMETRO_PARCIAL, fecha)
    except HTTPException as error:
        if error.status_code == 404:
            return False
        raise
    if not isinstance(valor, bool):
        raise TareaRechazada("El parámetro de débito parcial debe ser booleano.")
    return valor


def _siguiente(conn: Connection, fecha: date, cursor: int) -> int | None:
    return conn.execute(
        text("""
        SELECT TOP(1) c.IdCredito
        FROM Credito.Credito c
        CROSS APPLY (
            SELECT TOP(1) h.Autorizado,h.IdCuenta
            FROM Credito.CreditoDebitoConsentimiento h WITH (HOLDLOCK)
            WHERE h.IdCredito=c.IdCredito ORDER BY h.IdConsentimiento DESC
        ) consentimiento
        WHERE c.IdCredito>:cursor AND c.DebitoAutomatico=1
          AND consentimiento.Autorizado=1 AND consentimiento.IdCuenta=c.IdCuentaDesembolso
          AND c.Estado IN ('Vigente','Vencido')
          AND EXISTS(
              SELECT 1 FROM Credito.CreditoCuota q
              WHERE q.IdCredito=c.IdCredito AND q.Vencimiento<=:fecha
                AND q.ReemplazadaDesde IS NULL AND q.Estado NOT IN ('PAGADA','CANCELADA'))
          AND NOT EXISTS(
              SELECT 1 FROM Credito.CreditoDebitoIntento i
              WHERE i.IdCredito=c.IdCredito AND i.FechaContable=:fecha)
        ORDER BY c.IdCredito
        """),
        {"cursor": cursor, "fecha": fecha},
    ).scalar_one_or_none()


def intentar(
    conn: Connection, *, credito: int, fecha: date, canal: int, actor: int
) -> bool:
    """Una transacci?n guarda el intento, el eventual pago y el evento de auditor?a."""
    fila = conn.execute(
        text("""
        SELECT c.IdCuentaDesembolso AS Cuenta,RTRIM(c.IdAgencia) AS Agencia,c.IdCliente,
               consentimiento.AdmiteParcial,consentimiento.IdConsentimiento
        FROM Credito.Credito c WITH (UPDLOCK,HOLDLOCK)
        CROSS APPLY (
            SELECT TOP(1) h.Autorizado,h.IdCuenta,h.AdmiteParcial,h.IdConsentimiento
            FROM Credito.CreditoDebitoConsentimiento h WITH (HOLDLOCK)
            WHERE h.IdCredito=c.IdCredito ORDER BY h.IdConsentimiento DESC
        ) consentimiento
        WHERE c.IdCredito=:credito AND c.DebitoAutomatico=1
          AND consentimiento.Autorizado=1 AND consentimiento.IdCuenta=c.IdCuentaDesembolso
          AND c.Estado IN ('Vigente','Vencido')
          AND NOT EXISTS(
              SELECT 1 FROM Credito.CreditoDebitoIntento i WITH (UPDLOCK,HOLDLOCK)
              WHERE i.IdCredito=c.IdCredito AND i.FechaContable=:fecha)
        """),
        {"credito": credito, "fecha": fecha},
    ).one_or_none()
    if fila is None:
        return False
    clientes_repo.bloquear_cliente(conn, fila.IdCliente)
    pagos._datos_credito(conn, credito, agencia=fila.Agencia, cuenta=fila.Cuenta)
    cuotas = pagos._cuotas_exigibles(conn, credito, fecha)
    cuota = min(
        (cuota for cuota in cuotas if cuota.total > 0),
        key=lambda cuota: (cuota.vencimiento, cuota.numero),
        default=None,
    )
    if cuota is None:
        return False
    exigible = cuota.total
    # _datos_credito conserva el bloqueo de escritura sobre la cuenta hasta el commit.
    disponible = max(Decimal(0), Decimal(saldo_disponible(conn, fila.Cuenta)))
    monto = min(exigible, disponible)
    if 0 < monto < exigible and (
        not fila.AdmiteParcial or not _parcial_habilitado(conn, fecha)
    ):
        monto = Decimal(0)
    transaccion = None
    if monto:
        sistema = Usuario(
            id_usuario="sys",
            id_sesion="",
            id_organizacion=None,
            nombre="Sistema",
            email="",
            roles=(),
            permisos=(),
            id_agencia=fila.Agencia,
            id_interno=actor,
        )
        pago, _ = pagos.ejecutar_pago(
            conn,
            id_credito=credito,
            id_cuenta_origen=fila.Cuenta,
            agencia=fila.Agencia,
            monto=monto,
            clave=f"E916-{fecha:%Y%m%d}",
            canal=canal,
            pais="ECU",
            usuario=sistema,
            actor=actor,
            ip="",
            debito_automatico=True,
        )
        transaccion = pago.id_transaccion
        aplicado = conn.execute(
            text("""
            SELECT p.TotalPagado FROM Credito.CreditoCuotaPago p
            JOIN Transacciones.Transaccion t ON t.IdTransaccion=p.IdTransaccion
            JOIN Contabilidad.FechaContable f ON f.IdFechaContable=t.IdFechaContable
            WHERE p.IdTransaccion=:pago AND p.IdCuota=:cuota AND f.Fecha=:fecha
        """),
            {"pago": transaccion, "cuota": cuota.id_cuota, "fecha": fecha},
        ).scalar_one_or_none()
        if aplicado != monto:
            raise TareaRechazada(
                "El débito no quedó aplicado por el importe previsto a la cuota de ese d?a."
            )
    conn.execute(
        text("""
        INSERT Credito.CreditoDebitoIntento(IdCredito,FechaContable,IdCuota,Monto,IdTransaccion)
        VALUES(:credito,:fecha,:cuota,:monto,:transaccion)
        """),
        {
            "credito": credito,
            "fecha": fecha,
            "cuota": cuota.id_cuota,
            "monto": exigible,
            "transaccion": transaccion,
        },
    )
    encolar_evento(
        conn,
        codigo=CODIGO if transaccion is not None else SIN_FONDOS,
        sujeto="sys",
        organizacion=None,
        roles=[],
        agencia=fila.Agencia,
        sesion="",
        origen="",
        canal="SIS",
        tabla="Credito.Credito",
        id_objetivo=str(credito),
        descripcion="Intento de d?bito autom?tico de cuota de cr?dito.",
        cambios={
            "idCuota": cuota.id_cuota,
            "fechaContable": fecha.isoformat(),
            "monto": str(exigible),
            "montoDebitado": str(monto),
            "montoPendiente": str(exigible - monto),
            "idConsentimiento": fila.IdConsentimiento,
            "idTransaccion": transaccion,
        },
    )
    return transaccion is not None


def ejecutar() -> Conteo:
    with get_engine("seguridad").connect() as conn:
        actor = conn.execute(
            text("""
            SELECT UsuarioID FROM Organizacion.Usuarios
            WHERE KeyUsuario='sys' AND Estado='Inactivo'
        """)
        ).scalar_one_or_none()
    if actor is None:
        raise TareaRechazada("Falta la identidad del ejecutor autom?tico.")
    motor = get_engine("cooperativa")
    with motor.connect() as conn:
        fecha = obtener_fecha_contable_actual(conn)["fecha"]
        canal = conn.execute(
            text("""
            SELECT IdCanal FROM Canal.Canal
            WHERE CodigoCanal='SIS' AND Estado='A' AND RequiereJornadaCaja=0
        """)
        ).scalar_one_or_none()
    if canal is None:
        raise TareaRechazada("Falta el canal SIS para el d?bito autom?tico.")
    conteo = Conteo()
    cursor = 0
    while True:
        with motor.begin() as conn:
            credito = _siguiente(conn, fecha, cursor)
            if credito is None:
                return conteo
            cursor = credito
            conteo.procesados += 1
            conteo.modificados += intentar(
                conn, credito=credito, fecha=fecha, canal=canal, actor=actor
            )
