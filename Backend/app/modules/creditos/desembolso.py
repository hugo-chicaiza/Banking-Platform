"""Precondiciones del desembolso dentro de la transacción del núcleo monetario."""

from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal

from pydantic import ValidationError
from sqlalchemy import Connection, text
from sqlalchemy.engine import RowMapping

from app.core.api.errors import problema
from app.modules.contabilidad import repository as contabilidad_repo
from app.modules.contabilidad.asientos import (
    DistribucionContable,
    OperacionContable,
    generar_asiento,
)
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.creditos import configuracion
from app.modules.creditos.amortizacion import redondear, sumar_meses
from app.modules.creditos.configuracion_schemas import Banda
from app.modules.creditos.firmas import Requisito, evaluar_requisitos
from app.modules.creditos.schemas import Simulacion
from app.modules.cuentas import retenciones
from app.modules.organizacion import socios
from app.modules.parametros import general

_SOLICITUD = text("""
    SELECT s.Estado, s.CreadoPor, s.AprobadoPor, s.IdCuentaDestino, s.IdCliente, s.IdSubProducto,
           s.SistemaAmortizacion, cl.Estado AS EstadoCliente,
           COALESCE(s.InicioVigenciaAprobacion, CAST(s.FechaResolucion AS date)) AS InicioVigencia,
           (SELECT MAX(d.VersionPlan) FROM Credito.CreditoPlanDocumento d WITH (HOLDLOCK)
             WHERE d.IdSolicitud=s.IdSolicitud) AS VersionPlan
    FROM Credito.CreditoSolicitud s WITH (UPDLOCK,HOLDLOCK)
    JOIN Clientes.Cliente cl WITH (HOLDLOCK) ON cl.IdCliente=s.IdCliente
    WHERE s.IdSolicitud=:id AND s.IdAgencia=:agencia
""")
_APROBADOR = text("""
    SELECT 1 FROM Credito.CreditoAprobacion WITH (HOLDLOCK)
    WHERE IdSolicitud=:id AND (UsuarioID=:actor OR IdDelegante=:actor)
      AND Decision='APROBAR'
""")
_CUENTA = """
    SELECT 1
    FROM Cuentas.Cuenta c {bloqueo_cuenta}
    JOIN ProductosFinancieros.Producto p {bloqueo_producto} ON p.IdProducto=c.IdProducto
    WHERE c.IdCuenta=:cuenta AND c.IdCliente=:cliente AND c.Estado='Activa'
      AND p.TipoProducto='Cuenta' AND p.TipoCuenta='Ahorro'
"""


def participa_en_solicitud(
    conn: Connection, id_solicitud: int, solicitud: RowMapping, actor: int
) -> bool:
    return actor in (solicitud["CreadoPor"], solicitud["AprobadoPor"]) or bool(
        conn.execute(_APROBADOR, {"id": id_solicitud, "actor": actor}).scalar()
    )


def requisitos_desembolso(
    conn: Connection,
    id_solicitud: int,
    solicitud: RowMapping,
    fecha: date,
    *,
    confirmar: bool = False,
) -> list[Requisito]:
    cuenta_activa = conn.execute(
        text(
            _CUENTA.format(
                bloqueo_cuenta="WITH (UPDLOCK,HOLDLOCK)" if confirmar else "",
                bloqueo_producto="WITH (HOLDLOCK)" if confirmar else "",
            )
        ),
        {"cuenta": solicitud["IdCuentaDestino"], "cliente": solicitud["IdCliente"]},
    ).scalar()
    return evaluar_requisitos(
        conn, id_solicitud, solicitud, fecha, cuenta_activa=bool(cuenta_activa)
    )


def validar_desembolso(
    conn: Connection, id_solicitud: int, agencia: str, actor: int, fecha: date
) -> RowMapping:
    """Bloquea datos de decisión hasta que el llamador confirme o revierta la operación."""
    solicitud = (
        conn.execute(_SOLICITUD, {"id": id_solicitud, "agencia": agencia})
        .mappings()
        .one_or_none()
    )
    if solicitud is None:
        raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
    if participa_en_solicitud(conn, id_solicitud, solicitud, actor):
        raise problema(403, "SEGREGACION_DESEMBOLSO", "Otra persona debe desembolsar.")
    socios.exigir(conn, solicitud["IdCliente"])

    requisitos = requisitos_desembolso(
        conn, id_solicitud, solicitud, fecha, confirmar=True
    )
    faltantes = [r.codigo for r in requisitos if r.estado != "CUMPLIDO"]
    if solicitud["EstadoCliente"] != "Activo":
        faltantes.append("CLIENTE_HABILITADO")
    if faltantes:
        raise problema(
            409,
            "REQUISITOS_INCOMPLETOS",
            "Hay requisitos de desembolso pendientes.",
            bloqueos=faltantes,
        )
    return solicitud


def plan_final(
    aprobado: Simulacion,
    principal: Decimal,
    impuesto_retenido: Decimal,
    primer_vencimiento: date,
) -> Simulacion:
    """Conserva capital, interés y seguro aprobados y excluye de las cuotas el impuesto retenido.
    Un plan con regla de calendario llega ya con las fechas del desembolso."""
    con_regla = aprobado.regla_calendario is not None
    impuestos_restantes = aprobado.total_impuestos - impuesto_retenido
    if (
        not aprobado.plan
        or sum(c.capital for c in aprobado.plan) != principal
        or sum(c.total_impuestos for c in aprobado.plan) != aprobado.total_impuestos
        or not Decimal(0) <= impuesto_retenido < principal
        or impuestos_restantes < 0
    ):
        raise problema(
            409, "PLAN_DESACTUALIZADO", "El impuesto o el plan requieren revisión."
        )
    cuotas = []
    acumulado = Decimal(0)
    cantidad = len(aprobado.plan)
    for indice, cuota in enumerate(aprobado.plan, start=1):
        total_al_corte = redondear(impuestos_restantes * indice / cantidad)
        impuesto = total_al_corte - acumulado
        acumulado = total_al_corte
        cuotas.append(
            cuota.model_copy(
                update={
                    "vencimiento": cuota.vencimiento
                    if con_regla
                    else sumar_meses(primer_vencimiento, indice - 1),
                    "total_impuestos": impuesto,
                    "valor": cuota.capital
                    + cuota.interes
                    + cuota.total_seguros
                    + impuesto,
                }
            )
        )
    return aprobado.model_copy(
        update={
            "plan": cuotas,
            "cuota_referencial": cuotas[0].valor,
            "total_impuestos": impuestos_restantes,
            "costo_total": sum((cuota.valor for cuota in cuotas), Decimal(0)),
        }
    )


def registrar_credito(
    conn: Connection,
    id_solicitud: int,
    actor: int,
    comprobante: str,
    fecha: date,
    plan: Simulacion,
) -> int:
    """Inserta el crédito y su plan en la misma transacción de la operación monetaria."""
    if not conn.in_transaction():
        raise RuntimeError("El registro del crédito requiere una transacción activa.")
    credito = conn.execute(
        text("""
            SET NOCOUNT ON;
            INSERT Credito.Credito(
                NumeroCredito,IdSolicitud,IdCliente,IdSubProducto,IdAgencia,
                IdCuentaDesembolso,MontoOriginal,CapitalPendiente,TasaNominalAnual,
                Estado,EstadoCartera,FechaDesembolso,CreadoPor
            )
            SELECT :numero,IdSolicitud,IdCliente,IdSubProducto,IdAgencia,
                   IdCuentaDestino,Monto,Monto,TasaNominalAnual,
                   'Vigente','PorVencer',:fecha,:actor
            FROM Credito.CreditoSolicitud WITH (UPDLOCK,HOLDLOCK)
            WHERE IdSolicitud=:id AND Estado='APROBADA';
            SELECT CONVERT(bigint,SCOPE_IDENTITY());
        """),
        {
            "id": id_solicitud,
            "numero": comprobante,
            "fecha": fecha,
            "actor": actor,
        },
    ).scalar_one()
    if credito is None:
        raise problema(409, "SOLICITUD_NO_APROBADA", "No se pudo registrar el crédito.")

    version = conn.execute(
        text("""
            SELECT COALESCE(MAX(Version), 0) + 1
            FROM Credito.CreditoPlanAmortizacion WITH(UPDLOCK,HOLDLOCK)
            WHERE IdSolicitud=:id
        """),
        {"id": id_solicitud},
    ).scalar_one()
    conn.execute(
        text("""
            UPDATE Credito.CreditoPlanAmortizacion SET EsVigente=0
            WHERE IdSolicitud=:id AND EsVigente=1
        """),
        {"id": id_solicitud},
    )
    conn.execute(
        text("""
            UPDATE Credito.CreditoResumen SET EsVigente=0
            WHERE IdSolicitud=:id AND EsVigente=1
        """),
        {"id": id_solicitud},
    )
    conn.execute(
        text("""
            INSERT Credito.CreditoResumen(
                IdSolicitud,Version,NumeroTotalCuotas,Vencimiento,Capital,Interes,
                TotalSeguros,TotalImpuestos,SaldoFinal,RegistradoPor
            )
            VALUES(:id,:version,:cantidad,:vencimiento,:capital,:interes,
                   :seguros,:impuestos,:saldo,:actor)
        """),
        {
            "id": id_solicitud,
            "version": version,
            "cantidad": len(plan.plan),
            "vencimiento": plan.plan[-1].vencimiento,
            "capital": sum(c.capital for c in plan.plan),
            "interes": plan.total_intereses,
            "seguros": plan.total_seguros,
            "impuestos": plan.total_impuestos,
            "saldo": plan.plan[-1].saldo_final,
            "actor": actor,
        },
    )
    conn.execute(
        text("""
            INSERT Credito.CreditoPlanAmortizacion(
                IdSolicitud,Version,Numero,Vencimiento,SaldoInicial,Capital,Interes,
                TotalSeguros,TotalImpuestos,Valor,SaldoFinal,MotivoVersion
            )
            VALUES(:id,:version,:numero,:vencimiento,:saldo_inicial,:capital,:interes,
                   :total_seguros,:total_impuestos,:valor,:saldo_final,'DESEMBOLSO')
        """),
        [
            {**cuota.model_dump(), "id": id_solicitud, "version": version}
            for cuota in plan.plan
        ],
    )
    conn.execute(
        text("""
            INSERT Credito.CreditoCuota(
                IdSolicitud,IdPlanCuota,Numero,Vencimiento,CapitalOriginal,Interes,
                TotalSeguros,TotalImpuestos,IdCredito
            )
            SELECT IdSolicitud,IdPlanCuota,Numero,Vencimiento,Capital,Interes,
                   TotalSeguros,TotalImpuestos,:credito
            FROM Credito.CreditoPlanAmortizacion
            WHERE IdSolicitud=:id AND Version=:version
        """),
        {"credito": credito, "id": id_solicitud, "version": version},
    )
    conn.execute(
        text("""
            INSERT Credito.CreditoEvento(IdCredito,TipoEvento,Detalle,UsuarioID)
            VALUES(:credito,'Desembolso','Creación del crédito',:actor)
        """),
        {"credito": credito, "actor": actor},
    )
    return int(credito)


def repartir_cartera(
    capital_por_auxiliar: Mapping[int, Decimal], impuesto: Decimal
) -> DistribucionContable:
    """Distribuye SOLCA proporcionalmente y conserva el capital de cada auxiliar."""
    principal = sum(capital_por_auxiliar.values(), Decimal(0))
    if (
        not Decimal(0) <= impuesto < principal
        or impuesto != redondear(impuesto)
        or any(
            cuenta <= 0 or monto <= 0 or monto != redondear(monto)
            for cuenta, monto in capital_por_auxiliar.items()
        )
    ):
        raise ValueError("Capital por auxiliar o impuesto inválido.")
    netos: dict[int, Decimal] = {}
    impuestos: dict[int, Decimal] = {}
    capital_acumulado = impuesto_acumulado = Decimal(0)
    for cuenta, monto in sorted(capital_por_auxiliar.items()):
        capital_acumulado += monto
        corte = redondear(impuesto * capital_acumulado / principal)
        retenido = corte - impuesto_acumulado
        impuesto_acumulado = corte
        if monto > retenido:
            netos[cuenta] = monto - retenido
        if retenido:
            impuestos[cuenta] = retenido
    distribucion: dict[tuple[str, str | None, str], Mapping[int, Decimal]] = {
        ("PRODUCTO", "CARTERA", "PRINCIPAL"): netos
    }
    if impuestos:
        distribucion[("PRODUCTO", "CARTERA", "IMPUESTO")] = impuestos
    return distribucion


def capital_por_bandas(
    conn: Connection, id_subproducto: int, fecha: date, plan: Simulacion
) -> dict[int, Decimal]:
    """Resuelve la cartera original por orden de maduración del catálogo vigente."""
    configuradas = (
        configuracion.vigente(conn, "bandas", 0, fecha, solo_confirmadas=True) or []
    )
    bandas = sorted(
        (
            Banda.model_validate(fila)
            for fila in configuradas
            if fila.get("estadoCartera") == "PorVencer"
        ),
        key=lambda banda: banda.dias_desde,
    )
    if not 1 <= len(bandas) <= 5:
        raise problema(
            409, "BANDAS_NO_CONFIGURADAS", "Faltan bandas de cartera vigentes."
        )
    auxiliares: dict[int, int] = {}
    capital: dict[int, Decimal] = {}
    for cuota in plan.plan:
        dias = (cuota.vencimiento - fecha).days
        tramos = [
            tramo
            for tramo, banda in enumerate(bandas, start=1)
            if banda.dias_desde <= dias
            and (banda.dias_hasta is None or dias <= banda.dias_hasta)
        ]
        if len(tramos) != 1 or dias <= 0:
            raise problema(
                409, "BANDA_NO_DETERMINADA", "El vencimiento no tiene una banda única."
            )
        (tramo,) = tramos
        if tramo not in auxiliares:
            auxiliares[tramo] = cuenta_contable(
                conn,
                id_subproducto,
                "CARTERA",
                fecha,
                "POR_VENCER",
                "ORIGINAL",
                tramo,
            )
        auxiliar = auxiliares[tramo]
        capital[auxiliar] = capital.get(auxiliar, Decimal(0)) + cuota.capital
    return capital


def contabilizar_desembolso(
    conn: Connection,
    *,
    id_transaccion: int,
    actor: int,
    agencia: str,
    id_fecha_contable: int,
    instante: datetime,
    subproducto_credito: int,
    subproducto_destino: int,
    cuenta_solca: int | None,
    impuesto: Decimal,
    plan: Simulacion,
) -> int:
    calendario = contabilidad_repo.obtener_por_id(conn, id_fecha_contable)
    if calendario is None:
        raise problema(409, "FECHA_CONTABLE_NO_DISPONIBLE", "Falta la fecha contable.")
    fecha = calendario["fecha"]
    cartera = capital_por_bandas(conn, subproducto_credito, fecha, plan)
    principal = sum(cartera.values(), Decimal(0))
    neto = principal - impuesto
    capital = cuenta_contable(conn, subproducto_destino, "CAPITAL", fecha)
    if impuesto and cuenta_solca is None:
        raise problema(
            409, "SOLCA_SIN_AUXILIAR", "Falta el auxiliar contable del impuesto."
        )
    asiento = generar_asiento(
        conn,
        OperacionContable(
            codigo_plantilla="CREDITO_DESEMBOLSO_CUENTA",
            clave_evento=f"CRE-DESEMBOLSO:{id_transaccion}",
            id_agencia=agencia,
            id_fecha_contable=id_fecha_contable,
            id_usuario=actor,
            fecha_hora=instante,
            importes={"PRINCIPAL": neto, "IMPUESTO": impuesto},
            id_transaccion=id_transaccion,
            cuentas_por_rol={("CONTRAPRODUCTO", "CAPITAL"): capital},
            distribuciones=repartir_cartera(cartera, impuesto),
        ),
    )
    esperado = {("DEBITO", cuenta): monto for cuenta, monto in cartera.items()}
    esperado["CREDITO", capital] = neto
    if impuesto and cuenta_solca is not None:
        if cuenta_solca == capital or cuenta_solca in cartera:
            raise problema(
                409, "SOLCA_SIN_AUXILIAR", "El auxiliar del impuesto es incompatible."
            )
        esperado["CREDITO", cuenta_solca] = impuesto

    registrado: dict[tuple[str, int], Decimal] = {}
    for linea in contabilidad_repo.movimientos_asiento(conn, asiento):
        clave = (linea["tipo_movimiento"], linea["id_cuenta_contable"])
        registrado[clave] = registrado.get(clave, Decimal(0)) + linea["monto"]
    if registrado != esperado:
        raise problema(
            409,
            "ASIENTO_DESEMBOLSO_INVALIDO",
            "El asiento no refleja el reparto autorizado.",
        )
    return asiento


def cargar_plan_aprobado(
    conn: Connection, id_solicitud: int, version: int
) -> Simulacion:
    """Lee la instantánea de la versión seleccionada bajo el bloqueo de la solicitud."""
    plan = conn.execute(
        text("""
            SELECT PlanEstructurado
            FROM Credito.CreditoPlanDocumento WITH (HOLDLOCK)
            WHERE IdSolicitud=:id AND VersionPlan=:version
        """),
        {"id": id_solicitud, "version": version},
    ).scalar_one_or_none()
    if plan is not None:
        try:
            return Simulacion.model_validate_json(plan)
        except ValidationError:
            pass
    raise problema(
        409,
        "PLAN_APROBADO_NO_REPRODUCIBLE",
        "El plan aprobado debe contar con una instantánea estructurada comprobable.",
    )


def confirmar_desembolso(
    conn: Connection,
    *,
    id_solicitud: int,
    id_transaccion: int,
    actor: int,
    comprobante: str,
    instante: datetime,
    fecha_contable: date,
    neto: Decimal,
    impuesto: Decimal,
    plan: Simulacion,
) -> int:
    """Vincula la operación monetaria ya registrada y cierra el expediente aprobado."""
    principal = sum((cuota.capital for cuota in plan.plan), Decimal(0))
    if neto <= 0 or impuesto < 0 or neto + impuesto != principal:
        raise ValueError("El neto, el impuesto y el plan no cuadran.")
    numero_credito = str(id_solicitud)
    credito = registrar_credito(
        conn, id_solicitud, actor, numero_credito, fecha_contable, plan
    )
    conn.execute(
        text("""
            SET NOCOUNT ON;
            INSERT Credito.CreditoDesembolso(
                NumeroDesembolso,IdCliente,IdTipoCredito,IdCuentaDesembolso,IdAgencia,
                MontoDesembolsado,TasaNominalAnual,Estado,FechaDesembolso,FechaResolucion,
                AprobadoPor,DesembolsadoPor,IdTransaccionDesembolso,IdSolicitud,
                IdCredito,ImpuestoRetenido,MontoNeto
            )
            SELECT :comprobante,IdCliente,IdTipoCredito,IdCuentaDestino,IdAgencia,
                   Monto,TasaNominalAnual,'DESEMBOLSADO',:instante,FechaResolucion,
                   AprobadoPor,:actor,:transaccion,IdSolicitud,:credito,:impuesto,:neto
            FROM Credito.CreditoSolicitud
            WHERE IdSolicitud=:id AND Estado='APROBADA' AND Monto=:principal
              AND EXISTS (
                SELECT 1 FROM Transacciones.Transaccion t
                WHERE t.IdTransaccion=:transaccion
                  AND t.IdCuenta=Credito.CreditoSolicitud.IdCuentaDestino
                  AND t.TipoTransaccion='Desembolso_Credito'
                  AND t.Monto=:neto AND t.Estado='Completada'
              );
            IF @@ROWCOUNT<>1
                THROW 57682, 'La solicitud no coincide con el desembolso.', 1;

            UPDATE Credito.CreditoSolicitud SET Estado='DESEMBOLSADA'
            WHERE IdSolicitud=:id AND Estado='APROBADA';

            INSERT Credito.CreditoSolicitudHistorialEstado(
                IdSolicitud,Observacion,ModificadoPor,EstadoAnterior,EstadoNuevo,CodigoMotivo
            )
            VALUES(:id,N'Desembolso confirmado',:actor,'APROBADA','DESEMBOLSADA','CRE_DESEMBOLSO');
            SELECT 1;
        """),
        {
            "id": id_solicitud,
            "transaccion": id_transaccion,
            "actor": actor,
            "comprobante": comprobante,
            "instante": instante,
            "neto": neto,
            "impuesto": impuesto,
            "principal": principal,
            "credito": credito,
        },
    ).scalar_one()
    return credito


def constituir_deposito_garantia(
    conn: Connection,
    *,
    solicitud: int,
    version: int,
    credito: int,
    cuenta: int,
    agencia: str,
    actor: int,
    fecha: date,
    principal: Decimal,
) -> int | None:
    porcentaje = general.valor(conn, "CRE_GARANTIA_DEPOSITO_PORCENTAJE", fecha, agencia)
    if (
        not isinstance(porcentaje, (Decimal, int))
        or isinstance(porcentaje, bool)
        or not 0 <= porcentaje <= 100
    ):
        raise problema(
            409, "GARANTIA_NO_CONFIGURADA", "El porcentaje de garantía no es válido."
        )
    monto = redondear(principal * Decimal(porcentaje) / Decimal(100))
    if not monto:
        return None
    referencia = conn.execute(
        text("""
            SELECT TOP (1) CONVERT(varchar(36),Referencia)
            FROM Credito.CreditoEvidenciaDesembolso WITH (HOLDLOCK)
            WHERE IdSolicitud=:id AND VersionPlan=:version
              AND Tipo='GARANTIA_CONSTITUIDA' AND ValidadoPor IS NOT NULL
            ORDER BY ValidadoUTC DESC, Referencia
        """),
        {"id": solicitud, "version": version},
    ).scalar_one_or_none()
    if referencia is None:
        raise problema(
            409,
            "REQUISITOS_INCOMPLETOS",
            "Falta una garantía validada.",
            bloqueos=["GARANTIA_CONSTITUIDA"],
        )
    id_retencion = retenciones.crear_retencion(
        conn,
        retenciones.cuenta(conn, cuenta),
        retenciones.Alta.model_validate(
            {
                "tipoRetencion": "GarantiaCredito",
                "monto": monto,
                "motivo": "Depósito en garantía del crédito",
                "documentoReferencia": referencia,
            }
        ),
        actor,
        clave=f"CRE-GARANTIA:{solicitud}",
        modulo="Credito",
    )
    conn.execute(
        text(
            "UPDATE Credito.Credito SET IdRetencionGarantia=:retencion WHERE IdCredito=:credito"
        ),
        {"retencion": id_retencion, "credito": credito},
    )
    return id_retencion


def liberar_deposito_garantia(conn: Connection, credito: int, actor: int) -> int | None:
    """Libera la retención del crédito como parte de la transacción de su reverso."""
    fila = (
        conn.execute(
            text("""
            SELECT IdCuentaDesembolso,IdRetencionGarantia
            FROM Credito.Credito WITH (UPDLOCK,HOLDLOCK) WHERE IdCredito=:id
        """),
            {"id": credito},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "CREDITO_NO_ENCONTRADO", "El crédito no existe.")
    if fila["IdRetencionGarantia"] is None:
        return None
    cuenta = retenciones.cuenta(conn, fila["IdCuentaDesembolso"])
    retencion = retenciones.retencion(
        conn, fila["IdRetencionGarantia"], cuenta["IdCuenta"]
    )
    return retenciones.liberar_retencion(
        conn,
        cuenta,
        retencion,
        actor,
        "Reverso del desembolso",
        clave=f"CRE-GARANTIA-REVERSO:{credito}",
        modulo="Credito",
    )
