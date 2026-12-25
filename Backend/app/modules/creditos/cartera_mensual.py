"""Corte de cartera ejecutado al cerrar el último día contable del mes."""

from datetime import date
from decimal import Decimal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.operador import encolar_evento
from app.modules.contabilidad import repository
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.creditos import maduracion, provision, riesgo_revision
from app.modules.creditos.devengo import BaseDevengo
from app.modules.creditos.devengo_cierre import cartera_al_corte

CODIGO = "CRE_CALIFICACION_MENSUAL"


def _parametros(fecha: date) -> dict[str, int | date]:
    return {"anio": fecha.year, "mes": fecha.month, "fecha": fecha}


def _conciliar_provision(conn: Connection, fecha: date) -> None:
    params = _parametros(fecha)
    saldos = conn.execute(
        text("""
        SELECT p.IdCuentaProvision,RTRIM(c.IdAgencia) AS Agencia,SUM(p.Saldo) AS Saldo
        FROM Credito.ProvisionRevisionVigente(:fecha) p
        JOIN Credito.Credito c ON c.IdCredito=p.IdCredito
        GROUP BY p.IdCuentaProvision,c.IdAgencia
        """),
        params,
    ).all()
    mayor = conn.execute(
        text("""
        SELECT m.IdCuentaContable,RTRIM(m.IdAgencia) AS Agencia,
               SUM(CASE m.TipoMovimiento WHEN 'CREDITO' THEN m.Monto ELSE -m.Monto END) AS Saldo
        FROM Contabilidad.MovimientosContables m
        JOIN Contabilidad.AsientoContable a ON a.IdAsientoContable=m.IdAsientoContable
        JOIN Contabilidad.CuentasContables c ON c.IdCuentaContable=m.IdCuentaContable
        JOIN Contabilidad.FechaContable f ON f.IdFechaContable=a.IdFechaContable
        WHERE c.CodigoCuenta LIKE '1499%' AND f.Fecha<=:fecha
          AND a.Estado IN ('CONTABILIZADO','REVERSADO')
        GROUP BY m.IdCuentaContable,m.IdAgencia
        """),
        params,
    ).all()
    reporte = {
        (fila.IdCuentaProvision, fila.Agencia): fila.Saldo
        for fila in saldos
        if fila.Saldo
    }
    libros = {
        (fila.IdCuentaContable, fila.Agencia): fila.Saldo
        for fila in mayor
        if fila.Saldo
    }
    if reporte != libros:
        raise problema(
            409, "PROVISION_NO_CONCILIADA", "La provisión al corte difiere del mayor."
        )


def _registrar(
    conn: Connection, fecha: date, id_fecha: int, actor: int, fila, base: BaseDevengo
) -> None:
    previo = conn.execute(
        text("""
        SELECT TOP(1) p.Anio,p.Mes,p.ProvisionEjercicio,p.ProvisionAnteriores,v.IdCuentaProvision,p.Categoria
        FROM Credito.CreditoClasificacion p WITH(UPDLOCK,HOLDLOCK)
        JOIN Credito.ProvisionRevisionVigente(:fecha) v ON v.IdCredito=p.IdCredito
        WHERE p.IdCredito=:id AND p.Anio*12+p.Mes<:anio*12+:mes ORDER BY p.Anio DESC,p.Mes DESC
        """),
        {"id": base.credito, **_parametros(fecha)},
    ).one_or_none()
    if not base.saldo and (
        previo is None or not (previo.ProvisionEjercicio + previo.ProvisionAnteriores)
    ):
        return
    actual = anterior = Decimal(0)
    if previo is not None:
        anterior = previo.ProvisionAnteriores
        if previo.Anio == fecha.year:
            actual = previo.ProvisionEjercicio
        else:
            anterior += previo.ProvisionEjercicio
    dias = (fecha - fila.VencidaDesde).days if fila.VencidaDesde is not None else 0
    if base.saldo:
        categoria_previa = None
        recuperacion = False
        if base.condicion in {"REFINANCIADA", "REESTRUCTURADA"}:
            categoria_previa = previo.Categoria if previo is not None else None
            recuperacion = riesgo_revision.evaluar(
                conn,
                credito=base.credito,
                corte=fecha,
                categoria=categoria_previa,
                dias_mora=dias,
            )
        resultado = provision.calcular_vigente(
            conn,
            tipo_credito=fila.IdTipoCredito,
            corte=fecha,
            capital=base.saldo,
            dias_mora=dias,
            provision_ejercicio=actual,
            provision_anteriores=anterior,
            categoria_previa=categoria_previa,
            recuperacion_acreditada=recuperacion,
        )
    elif previo is not None:
        resultado = provision.ProvisionMes(
            previo.Categoria, Decimal(0), Decimal(0), Decimal(0), actual, anterior
        )
    else:
        return
    cuenta = cuenta_contable(
        conn, base.subproducto, "PROVISION", fecha, condicion=base.condicion
    )
    if (
        previo is not None
        and (actual or anterior)
        and previo.IdCuentaProvision != cuenta
    ):
        raise problema(
            409,
            "PROVISION_NO_CONCILIADA",
            "Cambió el auxiliar con provisión pendiente.",
        )
    asiento = provision.contabilizar_diferencia(
        conn,
        base=base,
        fecha=fecha,
        id_fecha=id_fecha,
        instante=ahora_ecuador(),
        actor=actor,
        resultado=resultado,
    )
    conn.execute(
        text("""
        INSERT Credito.CreditoClasificacion(IdCredito,Anio,Mes,DiasMora,Categoria,CapitalCorte,
           PorcentajeProvision,ProvisionEjercicio,ProvisionAnteriores,IdCuentaProvision,IdAsiento)
        VALUES(:id,:anio,:mes,:dias,:categoria,:capital,:porcentaje,:actual,:anterior,:cuenta,:asiento);
        UPDATE Credito.Credito SET CategoriaRiesgo=:categoria WHERE IdCredito=:id AND :capital>0;
        """),
        {
            "id": base.credito,
            **_parametros(fecha),
            "dias": dias,
            "categoria": resultado.categoria,
            "capital": base.saldo,
            "porcentaje": resultado.porcentaje,
            "actual": actual + resultado.aumento - resultado.liberar_ejercicio,
            "anterior": anterior - resultado.recuperar_anteriores,
            "cuenta": cuenta,
            "asiento": asiento,
        },
    )


def es_ultimo_dia(conn: Connection, fecha: date) -> bool:
    calendario = conn.execute(
        text("""
        SELECT MAX(CASE WHEN EsDiaContable=1 THEN Fecha END),MAX(Fecha)
        FROM Contabilidad.FechaContable WHERE Anio=:anio AND Mes=:mes
    """),
        _parametros(fecha),
    ).one()
    return calendario[0] == fecha and calendario[1] == _fin_mes(fecha)


def _fin_mes(fecha: date) -> date:
    from calendar import monthrange

    return fecha.replace(day=monthrange(fecha.year, fecha.month)[1])


def completar(conn: Connection, fecha: date, id_fecha: int, actor: int) -> int:
    repository.bloquear_contabilizacion(conn)
    if not es_ultimo_dia(conn, fecha):
        return 0
    params = _parametros(fecha)
    if conn.execute(
        text("""
        SELECT 1 FROM Credito.CreditoCorteMensual WITH(UPDLOCK,HOLDLOCK)
        WHERE Anio=:anio AND Mes=:mes
    """),
        params,
    ).scalar_one_or_none():
        return 0
    _conciliar_provision(conn, fecha)
    maduracion.validar_cinco_bandas(conn, fecha)
    cartera = []
    for fila in cartera_al_corte(conn, fecha, incluir_sin_capital=True):
        base = BaseDevengo(
            fila.IdCredito,
            fila.Agencia,
            fila.IdSubProducto,
            str(fila.Condicion).upper(),
            fila.Capital,
            fila.TasaNominalAnual,
        )
        if base.saldo:
            if fila.Suspendida is None and fila.EstadoCartera == "NoDevenga":
                raise problema(
                    409,
                    "BANDAS_CAPITAL_NO_CONCILIADO",
                    "Falta la evidencia de suspensión.",
                )
            cartera.append((base, bool(fila.Suspendida)))
        _registrar(conn, fecha, id_fecha, actor, fila, base)
    grupos = maduracion.contabilizar(
        conn,
        fecha=fecha,
        id_fecha=id_fecha,
        actor=actor,
        instante=ahora_ecuador(),
        cartera=cartera,
    )
    _conciliar_provision(conn, fecha)
    conn.execute(
        text("""
        INSERT Credito.CreditoCorteMensual(Anio,Mes,IdFechaContable,Creditos,GruposBandas)
        VALUES(:anio,:mes,:id,:creditos,:grupos)
    """),
        {**params, "id": id_fecha, "creditos": len(cartera), "grupos": grupos},
    )
    encolar_evento(
        conn,
        codigo=CODIGO,
        sujeto="sys",
        organizacion=None,
        roles=[],
        agencia=None,
        sesion="",
        origen="",
        canal="API",
        tabla="Credito.CreditoCorteMensual",
        id_objetivo=f"{fecha:%Y-%m}",
        descripcion="Corte mensual de cartera conciliado.",
        cambios={
            "creditos": len(cartera),
            "idUsuarioInterno": actor,
            "gruposBandas": grupos,
        },
    )
    return len(cartera)
