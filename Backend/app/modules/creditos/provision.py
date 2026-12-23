"""Cálculo mensual de la provisión de cartera con un catálogo confirmado."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.contabilidad import repository
from app.modules.contabilidad.asientos import OperacionContable
from app.modules.contabilidad.cuentas_producto import cuenta_contable
from app.modules.creditos import configuracion
from app.modules.creditos.cartera_devengo import _asentar
from app.modules.creditos.configuracion_schemas import Categoria
from app.modules.creditos.devengo import BaseDevengo

CENTAVO = Decimal("0.01")


@dataclass(frozen=True)
class ProvisionMes:
    categoria: str
    porcentaje: Decimal
    requerida: Decimal
    aumento: Decimal
    liberar_ejercicio: Decimal
    recuperar_anteriores: Decimal


def calcular(
    *,
    capital: Decimal,
    dias_mora: int,
    categorias: list[Categoria],
    provision_ejercicio: Decimal,
    provision_anteriores: Decimal,
    categoria_previa: str | None = None,
    recuperacion_acreditada: bool = False,
) -> ProvisionMes:
    for saldo in (capital, provision_ejercicio, provision_anteriores):
        if not saldo.is_finite() or saldo < 0 or saldo != saldo.quantize(CENTAVO):
            raise problema(
                409,
                "PROVISION_NO_CONCILIADA",
                "El monto debe ser no negativo y estar conciliado a centavos.",
            )
    if dias_mora < 0:
        raise problema(
            409, "PROVISION_NO_CONCILIADA", "Los días de mora no son válidos."
        )
    aplicables = [
        fila
        for fila in categorias
        if fila.dias_desde <= dias_mora
        and (fila.dias_hasta is None or dias_mora <= fila.dias_hasta)
    ]
    if len(aplicables) != 1:
        raise problema(
            409,
            "CATEGORIA_RIESGO_NO_DETERMINADA",
            "Debe existir una sola categoría vigente para los días de mora.",
        )
    categoria = aplicables[0]
    if categoria_previa is not None and categoria.categoria != categoria_previa:
        ordenadas = sorted(categorias, key=lambda fila: fila.dias_desde)
        posiciones = [
            indice
            for indice, fila in enumerate(ordenadas)
            if fila.categoria == categoria_previa
        ]
        if len(posiciones) != 1:
            raise problema(
                409,
                "CATEGORIA_RIESGO_HISTORICA_NO_CONCILIADA",
                "Concilie la calificación histórica con el catálogo vigente.",
            )
        limite = posiciones[0] - int(recuperacion_acreditada)
        categoria = ordenadas[max(ordenadas.index(categoria), limite)]
    requerida = (capital * categoria.porcentaje_provision / 100).quantize(
        CENTAVO, rounding=ROUND_HALF_UP
    )
    diferencia = requerida - provision_ejercicio - provision_anteriores
    liberar = max(-diferencia, Decimal(0))
    actual = min(liberar, provision_ejercicio)
    return ProvisionMes(
        categoria.categoria,
        categoria.porcentaje_provision,
        requerida,
        max(diferencia, Decimal(0)),
        actual,
        liberar - actual,
    )


def calcular_vigente(
    conn: Connection,
    *,
    tipo_credito: int,
    corte: date,
    capital: Decimal,
    dias_mora: int,
    provision_ejercicio: Decimal,
    provision_anteriores: Decimal,
    categoria_previa: str | None = None,
    recuperacion_acreditada: bool = False,
) -> ProvisionMes:
    filas = (
        configuracion.vigente(
            conn, "categorias", tipo_credito, corte, solo_confirmadas=True
        )
        or []
    )
    return calcular(
        capital=capital,
        dias_mora=dias_mora,
        categorias=[Categoria.model_validate(fila) for fila in filas],
        provision_ejercicio=provision_ejercicio,
        provision_anteriores=provision_anteriores,
        categoria_previa=categoria_previa,
        recuperacion_acreditada=recuperacion_acreditada,
    )


def contabilizar_diferencia(
    conn: Connection,
    *,
    base: BaseDevengo,
    fecha: date,
    id_fecha: int,
    instante: datetime,
    actor: int,
    resultado: ProvisionMes,
) -> int | None:
    rebaja = resultado.liberar_ejercicio + resultado.recuperar_anteriores
    if not resultado.aumento and not rebaja:
        return None
    if resultado.aumento and rebaja:
        raise problema(
            409,
            "PROVISION_NO_CONCILIADA",
            "La provisión tiene movimientos incompatibles.",
        )
    cuentas: dict[tuple[str, str | None], int] = {}
    prefijos = {"PROVISION": "1499"}
    if resultado.aumento or resultado.liberar_ejercicio:
        prefijos["GASTO_PROVISION"] = "4402"
    for rol, prefijo in prefijos.items():
        cuenta = cuenta_contable(
            conn,
            base.subproducto,
            rol,
            fecha,
            condicion=base.condicion if rol == "PROVISION" else None,
        )
        fila = repository.cuenta_para_plantilla(conn, cuenta)
        if fila is None or not str(fila["CodigoCuenta"]).startswith(prefijo):
            raise problema(
                409,
                "PROVISION_AUXILIAR_INVALIDO",
                "La cuenta de provisión es incompatible.",
            )
        cuentas["PRODUCTO", rol] = cuenta
    if resultado.recuperar_anteriores:
        recuperacion = conn.execute(
            text(
                "SELECT IdCuentaContable FROM Contabilidad.CuentasContables "
                "WHERE CodigoCuenta='560410' AND Estado=1 AND EsImputable=1"
            )
        ).scalar_one_or_none()
        if recuperacion is None:
            raise problema(
                409,
                "PROVISION_AUXILIAR_INVALIDO",
                "Falta la cuenta de recuperación 560410.",
            )
        cuentas["PRODUCTO", "RECUPERACION_PROVISION"] = recuperacion

    esperado = {}
    for lado, rol, monto in (
        ("DEBITO", "GASTO_PROVISION", resultado.aumento),
        ("CREDITO", "PROVISION", resultado.aumento),
        ("DEBITO", "PROVISION", rebaja),
        ("CREDITO", "GASTO_PROVISION", resultado.liberar_ejercicio),
        ("CREDITO", "RECUPERACION_PROVISION", resultado.recuperar_anteriores),
    ):
        if monto:
            esperado[lado, cuentas["PRODUCTO", rol]] = monto

    return _asentar(
        conn,
        OperacionContable(
            "CREDITO_PROVISION",
            f"CRE-PROVISION:{fecha:%Y%m}:{base.credito}",
            base.agencia,
            id_fecha,
            actor,
            instante,
            {
                "AUMENTO": resultado.aumento,
                "REBAJA": rebaja,
                "LIBERACION_EJERCICIO": resultado.liberar_ejercicio,
                "RECUPERACION_ANTERIORES": resultado.recuperar_anteriores,
            },
            cuentas_por_rol=cuentas,
        ),
        esperado,
    )
