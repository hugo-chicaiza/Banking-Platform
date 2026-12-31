"""GOB-I01 · Reglas de órganos, períodos, reelección y vacantes. Funciones puras.

K-GOB-29, K-GOB-30, K-GOB-46, K-GOB-54 a K-GOB-57, K-GOB-67, K-GOB-70 y K-GOB-96.
Los intervalos incluyen el día de inicio y excluyen el de cese.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

Estado = Literal["Vigente", "EnFuncionesHastaReemplazo", "PendienteRegistro"]

ASAMBLEA, ADMINISTRACION, VIGILANCIA, GERENCIA = (
    "AsambleaGeneral",
    "ConsejoAdministracion",
    "ConsejoVigilancia",
    "Gerencia",
)
CONSEJOS = frozenset({ADMINISTRACION, VIGILANCIA})
# Qué órganos admite cada cargo
ORGANOS_DE = {
    "Representante": frozenset({ASAMBLEA}),
    "Vocal": CONSEJOS,
    "Secretario": CONSEJOS,
    "Gerente": frozenset({GERENCIA}),
    "GerenteSubrogante": frozenset({GERENCIA}),
}
DIGNIDADES_DE = {
    ADMINISTRACION: frozenset({"Presidente", "Vicepresidente", "Secretario"}),
    VIGILANCIA: frozenset({"Presidente", "Secretario"}),
}
MAX_ANIOS = 4
MAX_PERIODOS = 2
ANIOS_SOCIO = 2
DIAS_REEMPLAZO = 30
SOCIOS_REPRESENTANTES = 200
REPRESENTANTES = (30, 100)
SOCIOS_ADMINISTRACION = 1000


@dataclass(frozen=True)
class Organo:
    id: int
    tipo: str
    modalidad: str | None
    anios: int


@dataclass(frozen=True)
class Miembro:
    id: int
    id_organo: int
    id_cliente: int
    cargo: str
    calidad: str
    eleccion: date | None
    # Desde cuándo ejerce: el registro o, en quien asume, el cese del titular
    desde: date | None
    fin: date | None
    # Solo la fecha real del registro externo; quien asume puede no tenerla todavía
    registro: date | None = None
    cese: date | None = None
    causa: str | None = None
    id_principal: int | None = None
    id_origen: int | None = None
    completa: bool = False
    historico: bool = False
    # Qué registro nació de su cese: el alta que lo reemplazó o quien asumió
    id_cierre: int | None = None

    @property
    def asumio(self) -> bool:
        """Asumió por el cese de su titular. Un vocal o un representante se elige: sin
        elección y con origen, no fue un alta."""
        return (
            self.cargo in ("Vocal", "Representante")
            and self.calidad == "Principal"
            and self.id_origen is not None
            and self.eleccion is None
        )

    def en_cargo(self, fecha: date) -> bool:
        return (
            self.desde is not None
            and self.desde <= fecha
            and (self.cese is None or self.cese > fecha)
        )


@dataclass(frozen=True)
class Periodo:
    inicio: date
    fin: date
    anios: int


@dataclass(frozen=True)
class Aviso:
    codigo: str
    id_organo: int | None
    id_miembro: int | None
    parametros: dict[str, Any]


def sumar_anios(fecha: date, anios: int) -> date:
    try:
        return fecha.replace(year=fecha.year + anios)
    except ValueError:  # 29 de febrero
        return fecha.replace(year=fecha.year + anios, day=28)


def estado(
    desde: date | None, fin: date | None, cese: date | None, fecha: date
) -> Estado:
    """El de esa fecha. De quien ya cesó, el que tenía su último día en el cargo."""
    if desde is None or desde > fecha:
        return "PendienteRegistro"
    corte = min(fecha, cese - timedelta(days=1)) if cese else fecha
    return "EnFuncionesHastaReemplazo" if fin is not None and corte > fin else "Vigente"


def visible(m: Miembro, fecha: date) -> bool:
    """En el cargo ese día, o ya elegido y a la espera de su registro."""
    if m.cese is not None and m.cese <= fecha:
        return False
    if m.desde is not None and m.desde <= fecha:
        return True
    # Lo histórico no pasó por la espera; sin fecha de elección solo queda mostrarlo
    return (
        not m.historico
        and (m.eleccion is None or m.eleccion <= fecha)
        and (m.eleccion is not None or m.desde is None)
    )


# --- Reelección ------------------------------------------------------------------------


def cuenta_periodo(m: Miembro) -> bool:
    """Solo un período propio como principal de un consejo; completar otro no cuenta, ni
    cesar el mismo día en que empezó."""
    return (
        m.cargo == "Vocal"
        and m.calidad == "Principal"
        and not m.completa
        and m.desde is not None
        and m.desde != m.cese
    )


def periodo(m: Miembro, anios: int, hasta: date) -> Periodo:
    """`hasta`: para quien sigue en funciones. Renunciar no acorta el período."""
    assert m.desde is not None and m.fin is not None  # nosec B101 - ya ejerce
    return Periodo(m.desde, max(m.fin, m.cese or max(hasta, m.desde)), anios)


def series(periodos: Iterable[Periodo]) -> list[list[Periodo]]:
    """Períodos seguidos: desde el fin más tardío no pasó el más largo de ellos."""
    grupos: list[list[Periodo]] = []
    for p in sorted(periodos, key=lambda p: (p.inicio, p.fin)):
        if grupos:
            serie = grupos[-1]
            fin, anios = max(q.fin for q in serie), max(q.anios for q in serie)
            if sumar_anios(fin, anios) > p.inicio:
                serie.append(p)
                continue
        grupos.append([p])
    return grupos


def serie_de(nuevo: Periodo, anteriores: Iterable[Periodo]) -> tuple[int, int]:
    """(cuántos seguidos van antes del nuevo, cuántos suma la serie con él)."""
    for grupo in series([*anteriores, nuevo]):
        for i, p in enumerate(grupo):
            if p is nuevo:
                return i, len(grupo)
    raise AssertionError("el período nuevo siempre está en una serie")


def reeleccion_permitida(
    nuevo: Periodo, anteriores: Iterable[Periodo], principal: bool
) -> bool:
    """Tras dos períodos seguidos, ningún cargo de vocal hasta que pase uno completo."""
    antes, total = serie_de(nuevo, anteriores)
    return antes < MAX_PERIODOS and (not principal or total <= MAX_PERIODOS)


# --- Fechas y reemplazos ---------------------------------------------------------------


def titular(m: Miembro, miembros: Mapping[int, Miembro]) -> Miembro:
    """De quién es el período que completa `m`; el suyo propio, si no completa otro."""
    while m.completa and m.id_origen is not None and m.id_origen in miembros:
        m = miembros[m.id_origen]
    return m


def es_temporal(m: Miembro, de: Miembro) -> bool:
    """Cubre la plaza del titular `de` solo por unos días."""
    return (
        m.completa
        and m.id != de.id
        and m.fin is not None
        and de.fin is not None
        and m.fin < de.fin
    )


def fin_de_periodo(
    registro: date,
    organo: Organo,
    cargo: str,
    calidad: str,
    completa: bool,
    origen: Miembro | None,
) -> tuple[date, bool]:
    """(fin, es un reemplazo temporal del consejo).

    Completar hereda el fin del titular. Cubrir una vacante sin completarla es la
    designación del consejo: dura como máximo 30 días.
    """
    if origen is not None and origen.fin is not None and origen.cese is not None:
        if completa:
            return origen.fin, False
        if cargo == "Vocal" and calidad == "Principal" and registro < origen.fin:
            return min(registro + timedelta(days=DIAS_REEMPLAZO), origen.fin), True
    return sumar_anios(registro, organo.anios), False


def suplente_que_asume(
    cesado: Miembro, miembros: Iterable[Miembro], fecha: date
) -> Miembro | None:
    """El suplente registrado más antiguo, aunque su registro sea posterior al cese si aún
    queda período. Al terminar el período no asume nadie."""
    if cesado.calidad != "Principal" or cesado.causa == "FinPeriodo":
        return None
    if not (cesado.desde is not None and cesado.desde <= fecha):
        return None
    suplentes = [
        m
        for m in miembros
        if m.calidad == "Suplente"
        and m.id_principal == cesado.id
        and m.cese is None
        and m.desde is not None
        and (m.desde <= fecha or cesado.fin is None or m.desde < cesado.fin)
    ]
    return min(suplentes, key=lambda m: (m.desde, m.id), default=None)


def _deja_vacante(m: Miembro, fecha: date) -> bool:
    return (
        m.calidad == "Principal"
        and not m.historico
        and m.causa != "FinPeriodo"
        and m.desde is not None
        and m.cese is not None
        and m.cese <= fecha
        and m.fin is not None
        and m.fin > fecha
    )


def vacantes(miembros: Sequence[Miembro], fecha: date) -> list[Miembro]:
    """Plazas que un principal dejó antes de su fin y nadie ocupa: de cada una, el último
    que la dejó. Un temporal que pasó sus días ya no la cubre."""
    por_id = {m.id: m for m in miembros}
    reemplazos: dict[int, list[Miembro]] = {}
    for m in miembros:
        if m.id_origen in por_id:
            de = titular(por_id[m.id_origen], por_id)
            reemplazos.setdefault(de.id, []).append(m)

    def cubre(r: Miembro, de: Miembro) -> bool:
        if not r.completa:  # abrió su propio período: la plaza pasó a ser suya
            return r.desde is not None and r.desde <= fecha
        vencido = es_temporal(r, de) and r.fin is not None and r.fin < fecha
        return r.en_cargo(fecha) and not vencido

    vacias = []
    for m in miembros:
        suyos = reemplazos.get(m.id, [])
        if (
            titular(m, por_id) is not m
            or not _deja_vacante(m, fecha)
            or any(cubre(r, m) for r in suyos)
        ):
            continue
        salidas = [
            (r.cese, r.id, r)
            for r in suyos
            if r.desde is not None and r.cese is not None and r.desde < r.cese <= fecha
        ]
        vacias.append(max(salidas)[2] if salidas else m)
    return vacias


# --- Composición -----------------------------------------------------------------------


def rango_administracion(socios: int) -> tuple[int, int]:
    return (3, 7) if socios <= SOCIOS_ADMINISTRACION else (5, 9)


def _principales(miembros: Iterable[Miembro], id_organo: int, cargo: str, fecha: date):
    return [
        m
        for m in miembros
        if m.id_organo == id_organo
        and m.cargo == cargo
        and m.calidad == "Principal"
        and m.en_cargo(fecha)
    ]


def avisos_de_composicion(
    organos: Sequence[Organo], miembros: Sequence[Miembro], socios: int, fecha: date
) -> list[Aviso]:
    """Avisos y no rechazos: los miembros se registran de uno en uno."""
    avisos: list[Aviso] = []
    asamblea = next((o for o in organos if o.tipo == ASAMBLEA), None)
    if socios > SOCIOS_REPRESENTANTES:
        actual = (
            len(_principales(miembros, asamblea.id, "Representante", fecha))
            if asamblea
            else 0
        )
        minimo, maximo = REPRESENTANTES
        if not minimo <= actual <= maximo:
            avisos.append(
                Aviso(
                    "REPRESENTANTES_FUERA_DE_RANGO",
                    asamblea.id if asamblea else None,
                    None,
                    {"actual": actual, "minimo": minimo, "maximo": maximo},
                )
            )
    for organo in organos:
        if organo.tipo not in CONSEJOS:
            continue
        principales = _principales(miembros, organo.id, "Vocal", fecha)
        actual = len(principales)
        minimo, maximo = (
            rango_administracion(socios) if organo.tipo == ADMINISTRACION else (3, 5)
        )
        if not minimo <= actual <= maximo:
            avisos.append(
                Aviso(
                    "VOCALES_FUERA_DE_RANGO",
                    organo.id,
                    None,
                    {"actual": actual, "minimo": minimo, "maximo": maximo},
                )
            )
        if organo.tipo == ADMINISTRACION and actual and actual % 2 == 0:
            avisos.append(
                Aviso("VOCALES_NUMERO_PAR", organo.id, None, {"actual": actual})
            )
        con_suplente = {
            m.id_principal
            for m in miembros
            if m.calidad == "Suplente" and m.en_cargo(fecha)
        }
        avisos += [
            Aviso("PRINCIPAL_SIN_SUPLENTE", organo.id, m.id, {})
            for m in principales
            if m.id not in con_suplente
        ]
    avisos += [aviso_vacante(m) for m in vacantes(miembros, fecha)]
    return avisos


def aviso_vacante(m: Miembro) -> Aviso:
    return Aviso("VACANTE", m.id_organo, m.id, {"fechaCese": m.cese})
