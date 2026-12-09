"""Cobro de una cuota exigible por cr?dito y d?a con consentimiento vigente."""

from datetime import date
from decimal import Decimal

from sqlalchemy import Connection, text

from app.core.database.db import get_engine
from app.core.security.auth import Usuario
from app.core.security.operador import encolar_evento
from app.core.tareas.ejecutor import Conteo, TareaRechazada
from app.modules.contabilidad.service import obtener_fecha_contable_actual
from app.modules.creditos import pagos

CODIGO = "CRE_DEBITO_AUTOMATICO"
SIN_FONDOS = "CRE_DEBITO_SIN_FONDOS"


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
        SELECT c.IdCuentaDesembolso AS Cuenta,RTRIM(c.IdAgencia) AS Agencia
        FROM Credito.Credito c WITH (UPDLOCK,HOLDLOCK)
        CROSS APPLY (
            SELECT TOP(1) h.Autorizado,h.IdCuenta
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
    pagos._datos_credito(conn, credito, agencia=fila.Agencia, cuenta=fila.Cuenta)
    cuotas = pagos._cuotas_exigibles(conn, credito, fecha)
    if not cuotas:
        return False
    cuota = min(cuotas, key=lambda q: (q.vencimiento, q.numero))
    monto = cuota.total
    if not monto:
        return False
    disponible = conn.execute(
        text("""SELECT Saldo-SaldoRetenido FROM Cuentas.Cuenta WITH (UPDLOCK,HOLDLOCK)
        WHERE IdCuenta=:cuenta"""),
        {"cuenta": fila.Cuenta},
    ).scalar_one()
    transaccion = None
    if Decimal(disponible) >= monto:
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
                "El d?bito no qued? aplicado a la cuota ?ntegra de ese d?a."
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
            "monto": monto,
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
            "monto": str(monto),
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
