"""GOB-I01 · Reglas del expediente: impedimentos, parentesco, papeles y títulos.
Funciones puras.

K-GOB-06, K-GOB-07, K-GOB-33, K-GOB-71, K-GOB-72, K-GOB-93, K-GOB-94, K-GOB-95,
K-GOB-117 y K-GOB-118. Las ventanas de un impedimento se cuentan desde la fecha del hecho
hasta el día en que se comprueba, nunca hasta una fecha anotada hacia atrás.
"""

from calendar import monthrange
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date

from app.modules.organizacion import gobierno_reglas as gobierno

VOCAL, REPRESENTANTE, GERENTE, SUBROGANTE = (
    "Vocal",
    "Representante",
    "Gerente",
    "GerenteSubrogante",
)
CONTROL, ELECCIONES = "Control", "Elecciones"

SIEMPRE = (0, 0)
# (años, meses) que dura cada impedimento
_DESTITUIDO = {"DestituidoCooperativa": (4, 0)}
# Sin fecha: es una condición actual, no un hecho
PARIENTE_DIRECTIVO, PARIENTE_EMPLEADO = "ParienteDirectivo", "ParienteEmpleado"
CONYUGE_DE_DIRECTIVO = "ConyugeDeDirectivo"
SIN_FECHA = frozenset({PARIENTE_DIRECTIVO, PARIENTE_EMPLEADO, CONYUGE_DE_DIRECTIVO})
_REPRESENTANTE_PROPIAS = {
    "EnExclusion": SIEMPRE,
    "Litigio": SIEMPRE,
    "VinculoContractual": SIEMPRE,
    "ProhibicionEstatutaria": SIEMPRE,
    "IncapacidadLegal": SIEMPRE,
    **_DESTITUIDO,
}
_REPRESENTANTE = {
    **_REPRESENTANTE_PROPIAS,
    PARIENTE_DIRECTIVO: SIEMPRE,
    PARIENTE_EMPLEADO: SIEMPRE,
}
_ADMINISTRADOR = {
    "ApoderadoOAuditor": SIEMPRE,
    "CargoEnOtraEntidad": SIEMPRE,
    "MoraSistemaFinanciero": SIEMPRE,
    "IncapacidadLegal": SIEMPRE,
    "Litigio": SIEMPRE,
    "CondenaPendiente": SIEMPRE,
    # La pregunta cubre los últimos 60 días: mientras diga Sí, no caduca
    "DeudaFirme": SIEMPRE,
    "CastigoCartera": (5, 0),
    "RemocionControl": (5, 0),
    "CondenaCumplida": (5, 0),
    "LiquidacionForzosa": (5, 0),
    PARIENTE_DIRECTIVO: SIEMPRE,
    **_DESTITUIDO,
}
_VOCAL = {
    **_ADMINISTRADOR,
    "EntidadLiquidada": (5, 0),
    "EmpresaQuiebra": (5, 0),
    "RemovidoSeps": (5, 0),
    "SancionSeps": SIEMPRE,
    "Proveedor": (2, 0),
}
_POR_CARGO = {
    VOCAL: _VOCAL,
    REPRESENTANTE: _REPRESENTANTE,
    GERENTE: _ADMINISTRADOR,
    SUBROGANTE: _ADMINISTRADOR,
}
_ELECCIONES = {
    "Candidato": SIEMPRE,
    "ParienteDeCandidato": SIEMPRE,
    CONYUGE_DE_DIRECTIVO: SIEMPRE,
    **_REPRESENTANTE_PROPIAS,
}
_COMITE = {**_DESTITUIDO, "ConflictoInteres": SIEMPRE}
_DE_CONTROL = {**_COMITE, PARIENTE_DIRECTIVO: SIEMPRE}
# Gravedad de la sanción -> (años, meses)
GRAVEDADES = {"MuyGrave": (5, 0), "Grave": (3, 0), "Leve": (0, 6)}
CON_GRAVEDAD = "SancionSeps"

NOMBRES = {
    "EnExclusion": "está en proceso de exclusión",
    "Litigio": "tiene un litigio con la cooperativa",
    "VinculoContractual": "tiene un vínculo contractual con la cooperativa",
    "ProhibicionEstatutaria": "incurre en una prohibición del estatuto",
    "DestituidoCooperativa": "fue destituido de un cargo en una cooperativa",
    "ApoderadoOAuditor": "es apoderado general o auditor",
    "CargoEnOtraEntidad": "tiene un cargo en otra entidad de la misma especie",
    "MoraSistemaFinanciero": "tiene mora en el sistema financiero",
    "IncapacidadLegal": "tiene una incapacidad legal",
    "CondenaPendiente": "tiene una sentencia condenatoria sin cumplir",
    "DeudaFirme": "tiene obligaciones en firme con el SRI o el IESS",
    "CastigoCartera": "le castigaron una obligación",
    "RemocionControl": "fue removido por el organismo de control",
    "CondenaCumplida": "cumplió una condena",
    "LiquidacionForzosa": "tiene sentencia por una liquidación forzosa",
    "EntidadLiquidada": "fue administrador de una entidad liquidada",
    "EmpresaQuiebra": "está ligado a una sociedad en cesación de pagos",
    "RemovidoSeps": "fue removido por la Superintendencia",
    "SancionSeps": "tiene una sanción de la Superintendencia",
    "Proveedor": "es proveedor de la cooperativa",
    "Candidato": "es candidato en la elección",
    "ParienteDeCandidato": "es pariente de un candidato",
    "ConflictoInteres": "tiene un conflicto de interés",
    PARIENTE_DIRECTIVO: "es pariente de un directivo de la cooperativa",
    PARIENTE_EMPLEADO: "es pariente de un empleado de la cooperativa",
    CONYUGE_DE_DIRECTIVO: "es cónyuge o conviviente de un directivo o empleado",
}


@dataclass(frozen=True)
class Respuesta:
    codigo: str
    declarado: bool
    hecho: date | None = None
    gravedad: str | None = None


def codigos(cargo: str | None = None, tipo_comite: str | None = None) -> list[str]:
    """Las preguntas de la declaración de un cargo o de un tipo de comité."""
    if tipo_comite is not None:
        propias = {ELECCIONES: _ELECCIONES, CONTROL: _DE_CONTROL}
        return list(propias.get(tipo_comite, _COMITE))
    return list(_POR_CARGO.get(cargo or "", {}))


def _sumar(fecha: date, anios: int, meses: int) -> date:
    fecha = gobierno.sumar_anios(fecha, anios)
    mas, mes = divmod(fecha.month - 1 + meses, 12)
    ultimo = monthrange(fecha.year + mas, mes + 1)[1]
    return date(fecha.year + mas, mes + 1, min(fecha.day, ultimo))


def con_plazo(codigo: str) -> bool:
    """Un hecho que caduca: un "No" posterior no lo borra. Lo demás es una condición
    actual, que sí se levanta."""
    ventanas = {**_VOCAL, **_ELECCIONES, **_COMITE}
    return codigo == CON_GRAVEDAD or ventanas.get(codigo, SIEMPRE) != SIEMPRE


def impide(r: Respuesta, hoy: date, eleccion: date | None = None) -> bool:
    """Declarado y dentro de su ventana. La de proveedor se cuenta hacia atrás desde la
    elección; sin ella, desde hoy."""
    if not r.declarado:
        return False
    if r.hecho is None:
        return True
    ventana = (
        GRAVEDADES.get(r.gravedad or "", SIEMPRE)
        if r.codigo == CON_GRAVEDAD
        else {**_VOCAL, **_ELECCIONES, **_COMITE}.get(r.codigo, SIEMPRE)
    )
    corte = (eleccion or hoy) if r.codigo == "Proveedor" else hoy
    return ventana == SIEMPRE or _sumar(r.hecho, *ventana) > corte


_MESES_DE_DECLARACION = 6


def declaracion_vigente(fecha: date, hoy: date) -> bool:
    """Sirve para registrar durante seis meses."""
    return _sumar(fecha, 0, _MESES_DE_DECLARACION) >= hoy


# --- Parentesco ------------------------------------------------------------------------

GRADOS_PROHIBIDOS = {"Consanguinidad": 4, "Afinidad": 2}
SIN_GRADO = frozenset({"Conyuge", "Conviviente"})
_GERENCIA = frozenset({GERENTE, SUBROGANTE})


def parentesco_cercano(vinculo: str, grado: int | None) -> bool:
    if vinculo in SIN_GRADO:
        return True
    return grado is not None and grado <= GRADOS_PROHIBIDOS.get(vinculo, 0)


def parentesco_alcanza(a: str, b: str, segmento: int | None) -> bool:
    """En segmento 5 no rige entre un vocal y el gerente."""
    otro = b if a == VOCAL else a if b == VOCAL else None
    return not (segmento == 5 and otro in _GERENCIA)


def admite_autorizacion(a: str, b: str) -> bool:
    return a == VOCAL and b == VOCAL


# --- Papeles ---------------------------------------------------------------------------

_HORAS = {1: 60, 2: 40, 3: 40, 4: 20, 5: 20}
_HORAS_MINIMAS = 20
ANIOS_CAPACITACION = 3
SEGMENTOS_CON_CALIFICACION = frozenset({1, 2, 3})
PAPELES_VOCAL = (
    "DeclaracionJuramentada",
    "Formulario",
    "Ficha",
    "Convocatoria",
    "ActaEleccion",
    "CertificadoAlDia",
)
# El provisional no sale de una elección: lo designa el consejo
_DE_ELECCION = frozenset({"Convocatoria", "ActaEleccion"})
NOMBRES_CLASE = {
    "Titulo": "título",
    "Capacitacion": "certificado de capacitación",
    "CertificadoAlDia": "certificado de estar al día",
    "DeclaracionJuramentada": "declaración juramentada",
    "Formulario": "formulario",
    "Ficha": "ficha",
    "Convocatoria": "convocatoria",
    "ActaEleccion": "acta de elección",
    "ActaDirectivos": "acta de designación de directivos",
    "AutorizacionSeps": "autorización de la Superintendencia",
    "Otro": "otro documento",
}


@dataclass(frozen=True)
class Papel:
    clase: str
    fecha: date
    horas: int | None = None
    afin: bool | None = None


def horas_exigidas(segmento: int | None) -> int:
    return max(_HORAS.get(segmento or 0, _HORAS_MINIMAS), _HORAS_MINIMAS)


def horas_constantes(papeles: Iterable[Papel], referencia: date) -> int:
    """Las de los tres años que terminan en la fecha de referencia; lo posterior no."""
    # Una referencia en los primeros años del calendario no tiene "tres años antes"
    desde = (
        date.min
        if referencia.year <= ANIOS_CAPACITACION
        else gobierno.sumar_anios(referencia, -ANIOS_CAPACITACION)
    )
    return sum(
        p.horas or 0
        for p in papeles
        if p.clase == "Capacitacion" and desde <= p.fecha <= referencia
    )


def antiguedad_exigida(del_estatuto: int | None) -> int:
    """Rige la mayor entre la de la norma y la del estatuto."""
    return max(gobierno.ANIOS_SOCIO, del_estatuto or 0)


def con_antiguedad(socio_desde: date | None, fecha: date, anios: int) -> bool:
    return socio_desde is not None and gobierno.sumar_anios(socio_desde, anios) <= fecha


def tiene_titulo(papeles: Iterable[Papel], afin: bool = False) -> bool:
    return any(p.clase == "Titulo" and (p.afin or not afin) for p in papeles)


def papeles_faltantes(
    cargo: str,
    segmento: int | None,
    papeles: Iterable[Papel],
    referencia: date,
    provisional: bool = False,
) -> list[tuple[str, str]]:
    """(código, detalle) de lo que falta. El gerente solo necesita su declaración."""
    if cargo not in (VOCAL, REPRESENTANTE):
        return []
    papeles = list(papeles)
    salida = []
    exigidas, constan = (
        horas_exigidas(segmento),
        horas_constantes(papeles, referencia),
    )
    if constan < exigidas:
        salida.append(
            (
                "CAPACITACION_INSUFICIENTE",
                (
                    f"{exigidas} horas de capacitación de los últimos 3 años "
                    f"(constan {constan})"
                ),
            )
        )
    if cargo == VOCAL and segmento in SEGMENTOS_CON_CALIFICACION:
        clases = {p.clase for p in papeles}
        exigidos = (
            [c for c in PAPELES_VOCAL if c not in _DE_ELECCION] + ["ActaDirectivos"]
            if provisional
            else PAPELES_VOCAL
        )
        salida += [
            ("DOCUMENTO_FALTANTE", NOMBRES_CLASE[c])
            for c in exigidos
            if c not in clases
        ]
    return salida


# --- Títulos ---------------------------------------------------------------------------

_TITULADOS_MINIMOS = 2


def titulados_minimos(principales: int, segmento: int | None) -> int:
    """Cuántos vocales con título necesita un consejo de `principales` puestos; vale por
    separado para principales y suplentes. Segmentos 1 y 2: la mayoría. Segmento 3: la
    mitad. En 3 y 4, nunca menos de 2."""
    if segmento in (1, 2):
        minimo = principales // 2 + 1
    elif segmento == 3:
        minimo = max(principales // 2, _TITULADOS_MINIMOS)
    elif segmento == 4:
        minimo = _TITULADOS_MINIMOS
    else:
        return 0
    return min(minimo, principales)


def titulados_imposibles(principales: int, minimo: int, sin_titulo: int) -> bool:
    """Con tantos sin título ya no quedan puestos para llegar al mínimo."""
    return sin_titulo > principales - minimo


def validar_respuestas(
    respuestas: Iterable[Respuesta], exigidos: list[str], hoy: date
) -> str | None:
    """El motivo por el que una declaración no es válida; None si lo es."""
    lista = list(respuestas)
    dados: Mapping[str, Respuesta] = {r.codigo: r for r in lista}
    if len(dados) != len(lista) or set(dados) != set(exigidos):
        return "Responda una sola vez cada pregunta de la declaración de ese cargo."
    for r in lista:
        if not r.declarado:
            if r.hecho is not None or r.gravedad is not None:
                return (
                    "La fecha y la gravedad acompañan solo a una respuesta afirmativa."
                )
            continue
        if r.hecho is None and r.codigo not in SIN_FECHA:
            return "Indique la fecha del hecho."
        if r.hecho is not None and r.hecho > hoy:
            return "La fecha del hecho es futura."
        if (r.codigo == CON_GRAVEDAD) != (r.gravedad is not None):
            return "La gravedad corresponde a la sanción y es obligatoria en ella."
    return None
