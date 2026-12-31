"""PAR-I09.2 · Qué pasaría al absorber: personas repetidas, equivalencias y cuadre.

Solo lee. La confirmación repite esta misma comprobación antes de escribir (ASVS 2.2.3)."""

from collections import defaultdict
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.clientes.schemas import (
    ClienteCreate,
    DatosAltaCliente,
    RiesgoCreate,
)
from app.modules.sistema.absorciones.schemas import (
    Cuadre,
    Filas,
    Hallazgo,
    Repetido,
    Simulacion,
    SinEquivalencia,
)

_DIRECCION = (
    "idCiudad",
    "codigoPais",
    "sector",
    "calleDireccion",
    "referenciaUbicacion",
    "codigoPostal",
)
_RIESGO = ("esPEP", "antecedentes", "observaciones")
_SI_NO = {"SI": True, "SÍ": True, "TRUE": True, "NO": False, "FALSE": False}


def riesgo_de(fila: dict[str, Any]) -> RiesgoCreate:
    """La declaración de la evaluación de riesgo. `esPEP` no se supone: va siempre."""
    valor = {k: "" if fila.get(k) is None else str(fila[k]).strip() for k in _RIESGO}
    return RiesgoCreate.model_validate(
        {
            "esPEP": _SI_NO.get(valor["esPEP"].upper()),
            "antecedentes": [
                a.strip() for a in valor["antecedentes"].split(";") if a.strip()
            ],
            "observaciones": valor["observaciones"] or None,
        }
    )


def cliente_de(fila: dict[str, Any]) -> DatosAltaCliente:
    """Columnas planas; las de la dirección se agrupan. Pide lo mismo que un alta."""
    datos = {
        k: str(v).strip()
        for k, v in fila.items()
        if k not in ("numeroAnterior", *_RIESGO)
        and str(v if v is not None else "").strip()
    }
    datos["direccion"] = {k: datos.pop(k) for k in _DIRECCION if k in datos}  # type: ignore[assignment]
    modelo = (
        DatosAltaCliente if datos.get("tipoCliente") == "Juridico" else ClienteCreate
    )
    if modelo is DatosAltaCliente:
        datos.setdefault("nombres", None)  # type: ignore[arg-type]
        datos.setdefault("fechaNacimiento", None)  # type: ignore[arg-type]
        datos.pop("email", None)
    return modelo.model_validate(datos)


def _importe(valor: Any) -> Decimal | None:
    try:
        numero = Decimal(str(valor).strip())
    except (InvalidOperation, ValueError):
        return None
    if not numero.is_finite() or numero < 0 or numero >= Decimal("1e15"):
        return None
    return numero if numero == numero.quantize(Decimal("0.01")) else None


def _texto(fila: dict[str, Any], campo: str) -> str:
    return str(fila.get(campo) or "").strip()


ESTADOS_CUENTA = {"": "Activa", "ACTIVA": "Activa"} | {
    "INACTIVA": "Inactiva",
    "BLOQUEADA": "Bloqueada",
}


def estado_de(fila: dict[str, Any]) -> tuple[str | None, str]:
    """Estado con el que entra la cuenta y por qué; None si no es admisible."""
    estado = ESTADOS_CUENTA.get(_texto(fila, "estado").upper())
    motivo = _texto(fila, "motivo")
    if estado not in (None, "Activa") and not 0 < len(motivo) <= 200:
        estado = None
    return estado, motivo


def simular(
    anexos: dict[str, Filas],
    equivalencias: dict[tuple[str, str], str],
    *,
    subproductos: dict[str, str | None],
    cuentas_contables: dict[str, str],
    existe_cliente: Callable[[str], bool],
    revisar_alta: Callable[[DatosAltaCliente], None],
    revisar_riesgo: Callable[[RiesgoCreate], None],
    numeros_usados: set[tuple[str, str]],
) -> Simulacion:
    """`subproductos`: código destino -> su cuenta contable de depósitos.
    `cuentas_contables`: código destino -> naturaleza (solo activas e imputables)."""
    hallazgos: list[Hallazgo] = []
    faltan: set[tuple[str, str]] = set()

    def anotar(anexo: Any, numero: int, motivo: str) -> None:
        hallazgos.append(Hallazgo(anexo=anexo, numero_fila=numero, motivo=motivo))

    clientes: dict[str, str] = {}  # número anterior -> identificación
    personas: set[str] = set()  # identificaciones ya vistas en el archivo
    repetidos: list[Repetido] = []
    for n, fila in enumerate(anexos.get("CLIENTES", []), start=1):
        numero = _texto(fila, "numeroAnterior")
        if not numero or len(numero) > 40:
            anotar("CLIENTES", n, "Falta el número anterior o supera 40 caracteres.")
        elif numero in clientes:
            anotar("CLIENTES", n, "El número anterior se repite en el archivo.")
        elif ("CLIENTE", numero) in numeros_usados:
            anotar("CLIENTES", n, "Ese número anterior ya fue absorbido.")
        else:
            identificacion = _texto(fila, "identificacion").upper()
            clientes[numero] = identificacion
            if identificacion in personas:
                repetidos.append(Repetido(numero_fila=n, numero_anterior=numero))
                continue
            personas.add(identificacion)
            try:
                if identificacion and existe_cliente(identificacion):
                    repetidos.append(Repetido(numero_fila=n, numero_anterior=numero))
                    continue
                revisar_alta(cliente_de(fila))
                revisar_riesgo(riesgo_de(fila))
            except ValidationError as exc:
                campos = sorted({str(e["loc"][-1]) for e in exc.errors() if e["loc"]})
                anotar(
                    "CLIENTES",
                    n,
                    f"Datos incompletos o no válidos: {', '.join(campos)}.",
                )
            except HTTPException as exc:
                detalle: Any = exc.detail
                anotar(
                    "CLIENTES", n, str(detalle.get("message", "No se puede registrar."))
                )

    saldos: dict[str, Decimal] = defaultdict(Decimal)
    cuentas: set[str] = set()
    for n, fila in enumerate(anexos.get("CUENTAS", []), start=1):
        numero = _texto(fila, "numeroAnterior")
        origen = _texto(fila, "codigoSubProducto")
        saldo = _importe(fila.get("saldo"))
        destino = equivalencias.get(("SUBPRODUCTO", origen))
        if not numero or len(numero) > 40 or numero in cuentas:
            anotar("CUENTAS", n, "El número de cuenta anterior falta o se repite.")
            continue
        cuentas.add(numero)
        if ("CUENTA", numero) in numeros_usados:
            anotar("CUENTAS", n, "Esa cuenta ya fue absorbida.")
        elif _texto(fila, "clienteAnterior") not in clientes:
            anotar("CUENTAS", n, "Su titular no está en el anexo de clientes.")
        elif saldo is None:
            anotar(
                "CUENTAS", n, "El saldo debe ser un importe de dos decimales, desde 0."
            )
        elif estado_de(fila)[0] is None:
            anotar(
                "CUENTAS",
                n,
                "El estado es ACTIVA, INACTIVA o BLOQUEADA; las dos últimas piden motivo.",
            )
        elif destino is None:
            faltan.add(("SUBPRODUCTO", origen))
        elif not subproductos.get(destino):
            anotar(
                "CUENTAS",
                n,
                f"El subproducto {destino} no existe o no tiene cuenta contable.",
            )
        else:
            saldos[str(subproductos[destino])] += saldo

    balance: dict[str, Decimal] = defaultdict(Decimal)
    deudor = acreedor = Decimal(0)
    for n, fila in enumerate(anexos.get("BALANCE", []), start=1):
        origen = _texto(fila, "codigoCuenta")
        saldo = _importe(fila.get("saldo"))
        destino = equivalencias.get(("CUENTA_CONTABLE", origen))
        if saldo is None:
            anotar(
                "BALANCE", n, "El saldo debe ser un importe de dos decimales, desde 0."
            )
        elif destino is None:
            faltan.add(("CUENTA_CONTABLE", origen))
        elif destino not in cuentas_contables:
            anotar(
                "BALANCE", n, f"La cuenta {destino} no existe o no admite movimientos."
            )
        else:
            balance[destino] += saldo
            if cuentas_contables[destino] == "DEUDORA":
                deudor += saldo
            else:
                acreedor += saldo

    # Las cuentas de depósitos se comparan siempre; el resto entra tal como se declaró
    de_depositos = {c for c in subproductos.values() if c}
    cuadre = [
        Cuadre(
            codigo_cuenta=c,
            saldo_balance=balance.get(c, Decimal(0)),
            saldo_anexo=saldos.get(c, Decimal(0)),
            diferencia=balance.get(c, Decimal(0)) - saldos.get(c, Decimal(0)),
        )
        for c in sorted(de_depositos & (set(balance) | set(saldos)))
    ]
    sin_equivalencia = [
        SinEquivalencia(catalogo=c, codigo=v)  # type: ignore[arg-type]
        for c, v in sorted(faltan)
    ]
    return Simulacion(
        clientes=len(clientes),
        nuevos=len(clientes) - len(repetidos),
        unidos=len(repetidos),
        repetidos=repetidos,
        cuentas=len(cuentas),
        total_cuentas=sum(saldos.values(), Decimal(0)),
        total_deudor=deudor,
        total_acreedor=acreedor,
        cuadre=cuadre,
        sin_equivalencia=sin_equivalencia,
        hallazgos=hallazgos,
        puede_confirmar=bool(clientes)
        and bool(balance)
        and not hallazgos
        and not faltan
        and deudor == acreedor
        and all(c.diferencia == 0 for c in cuadre),
    )
