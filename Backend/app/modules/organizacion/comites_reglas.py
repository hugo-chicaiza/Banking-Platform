"""GOB-I01 · Reglas de comités, comisiones y cargos de control. Funciones puras.

K-GOB-10, K-GOB-44, K-GOB-73, K-GOB-114, K-GOB-116, K-GOB-117, K-PLD-29, K-RIE-05 y
K-SEG-13. Un integrante ocupa su puesto desde `desde` hasta su salida: un período
vencido no lo libera. El fin es exclusivo: ese día ya está vencido y se puede renovar.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.modules.organizacion import gobierno_reglas as gobierno

PRESIDENTE, SECRETARIO = "Presidente", "Secretario"
TITULAR, SUPLENTE, DELEGADO = "Titular", "Suplente", "Delegado"
VOCAL_ADMINISTRACION, VOCAL_VIGILANCIA = "VocalAdministracion", "VocalVigilancia"
VOCAL, GERENTE, REPRESENTANTE, EMPLEADO = (
    "Vocal",
    "Gerente",
    "Representante",
    "Empleado",
)


@dataclass(frozen=True)
class Tipo:
    # Función -> cuántos titulares a la vez
    funciones: Mapping[str, int]
    # Años que fija la norma; None: los pone la cooperativa o no hay período
    fijo: int | None = None
    anios_obligatorios: bool = False
    # Sin período: ni el comité ni sus integrantes tienen fin
    sin_fin: bool = False
    una_reeleccion: bool = False


_CUMPLIMIENTO = (
    VOCAL_ADMINISTRACION,
    "RepresentanteLegal",
    "OficialCumplimiento",
    "Operaciones",
    "Tecnica",
    "Comercial",
    "Riesgos",
    "Legal",
    "AuditorInterno",
    "Secretaria",
)
TIPOS = {
    "Educacion": Tipo({VOCAL: 3}, fijo=1, una_reeleccion=True),
    "Especial": Tipo({VOCAL: 3}, fijo=1, una_reeleccion=True),
    "ResolucionConflictos": Tipo({"Socio": 3, "Legal": 1}, fijo=1, una_reeleccion=True),
    "BuenGobierno": Tipo(
        {"Socio": 2, VOCAL_ADMINISTRACION: 1, VOCAL_VIGILANCIA: 1, GERENTE: 1}, fijo=2
    ),
    "Elecciones": Tipo({"Socio": 3}, anios_obligatorios=True),
    "Cumplimiento": Tipo(dict.fromkeys(_CUMPLIMIENTO, 1)),
    "Riesgos": Tipo({VOCAL_ADMINISTRACION: 1, GERENTE: 1, "Riesgos": 1}),
    "Control": Tipo(
        dict.fromkeys(
            (
                "OficialCumplimiento",
                "ResponsableLavado",
                "AuditorInterno",
                "ResponsableUnidadRiesgos",
                "AdministradorRiesgos",
            ),
            1,
        ),
        sin_fin=True,
    ),
}
# (tipo, función) -> suplentes por titular
SUPLENTES = {("Elecciones", "Socio"): 2, ("Control", "OficialCumplimiento"): 1}
SIN_VOTO = frozenset(
    {
        ("ResolucionConflictos", "Legal"),
        ("Cumplimiento", "AuditorInterno"),
        ("Cumplimiento", "Secretaria"),
    }
)
# En estos preside el vocal del Consejo de Administración
PRESIDE_VOCAL = frozenset({"Cumplimiento", "Riesgos"})
# Sin captación ni colocación: los roles de caja y de crédito (core/security)
FUNCIONES_SIN_CAJA_NI_CREDITO = frozenset(
    {"AdministradorRiesgos", "ResponsableUnidadRiesgos"}
)
# ADMIN abre cuentas y tramita créditos; SUPERVISOR desembolsa y reversa en ventanilla
ROLES_CAJA_CREDITO = frozenset(
    {"CAJERO", "ASESOR", "APROBADOR_CREDITO", "ADMIN", "SUPERVISOR"}
)
CARGO_DE_FUNCION = {
    VOCAL: frozenset({VOCAL_ADMINISTRACION, VOCAL_VIGILANCIA}),
    VOCAL_ADMINISTRACION: frozenset({VOCAL_ADMINISTRACION}),
    VOCAL_VIGILANCIA: frozenset({VOCAL_VIGILANCIA}),
    GERENTE: frozenset({GERENTE}),
}
# Fijos de la norma, además de los que configure cada comité
INCOMPATIBLES_FIJOS = {"Elecciones": frozenset({EMPLEADO, GERENTE, VOCAL})}
ANIOS_SIN_SER_VOCAL = 2
PRIMER_DIA = date(2000, 1, 1)
MAX_ANIOS_DELEGACION = 4
SUBROGANTE = "GerenteSubrogante"
_CONTROL_REQUERIDO = ("OficialCumplimiento", "ResponsableLavado", "AuditorInterno")
_OBLIGATORIOS = ("Educacion", "ResolucionConflictos")


class Rechazo(Exception):
    def __init__(self, status: int, code: str, mensaje: str) -> None:
        super().__init__(mensaje)
        self.status, self.code, self.mensaje = status, code, mensaje


@dataclass(frozen=True)
class Comite:
    id: int
    tipo: str
    anios: int | None
    incompatibles: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Integrante:
    id: int
    id_comite: int
    # `cliente:ID` o `usuario:ID`
    persona: str
    funcion: str
    calidad: str
    desde: date
    hasta: date | None = None
    cese: date | None = None
    id_titular: int | None = None
    puesto: str | None = None
    # La renovación que la cerró
    id_cierre: int | None = None

    def ocupa(self, fecha: date) -> bool:
        """Hasta que se registre su salida, también con el período vencido."""
        return self.desde <= fecha and (self.cese is None or fecha < self.cese)

    def vencido(self, fecha: date) -> bool:
        """Como en los consejos, el fin es exclusivo."""
        return self.hasta is not None and self.hasta <= fecha

    def coincide(self, otro: "Integrante") -> bool:
        if self.desde == self.cese or otro.desde == otro.cese:  # salió el mismo día
            return False
        return (otro.cese is None or self.desde < otro.cese) and (
            self.cese is None or otro.desde < self.cese
        )


@dataclass(frozen=True)
class Persona:
    """Lo que se sabe de quien entra. Sin coincidencia de cédula no se afirma nada."""

    claves: frozenset[str]
    es_cliente: bool
    es_personal: bool
    roles: frozenset[str] = frozenset()
    # Los que exige una función, el día en que empieza
    cargos: frozenset[str] = field(default_factory=frozenset)
    # Los que cuentan como incompatibles, desde que empieza hasta hoy
    tenidos: frozenset[str] = field(default_factory=frozenset)
    fue_vocal: bool = False


@dataclass(frozen=True)
class Aviso:
    codigo: str
    id_comite: int | None
    id_integrante: int | None
    parametros: dict[str, Any]


def con_voto(tipo: str, funcion: str) -> bool:
    return (tipo, funcion) not in SIN_VOTO


# --- Cargos en los órganos -------------------------------------------------------------


def cargos_en(
    miembros: Iterable[gobierno.Miembro],
    organos: Mapping[int, gobierno.Organo],
    clientes: frozenset[int],
    fecha: date,
) -> frozenset[str]:
    cargos: set[str] = set()
    for m in miembros:
        if m.id_cliente not in clientes or not m.en_cargo(fecha):
            continue
        if m.cargo == VOCAL:
            cargos.add(VOCAL)
            if m.calidad == "Principal":
                cargos.add(
                    VOCAL_ADMINISTRACION
                    if organos[m.id_organo].tipo == gobierno.ADMINISTRACION
                    else VOCAL_VIGILANCIA
                )
        elif m.cargo in (GERENTE, REPRESENTANTE):
            cargos.add(m.cargo)
    return frozenset(cargos)


def cargos_durante(
    miembros: Iterable[gobierno.Miembro],
    clientes: frozenset[int],
    desde: date,
    hasta: date,
) -> frozenset[str]:
    """Los que pueden ser incompatibles y se ejercieron algún día del intervalo. El
    gerente subrogante cuenta como gerente."""
    return frozenset(
        GERENTE if m.cargo == SUBROGANTE else m.cargo
        for m in miembros
        if m.id_cliente in clientes
        and m.cargo in (VOCAL, GERENTE, SUBROGANTE, REPRESENTANTE)
        and m.desde is not None
        and m.desde <= hasta
        and (m.cese is None or m.cese > desde)
    )


def fue_vocal(
    miembros: Iterable[gobierno.Miembro],
    clientes: frozenset[int],
    desde: date,
    hasta: date,
) -> bool:
    """Vocal en el año fiscal de `desde` o los dos anteriores, o después."""
    limite = date(desde.year - ANIOS_SIN_SER_VOCAL, 1, 1)
    return any(
        m.cargo == VOCAL
        and m.id_cliente in clientes
        and m.desde is not None
        and m.desde <= hasta
        and (m.cese is None or m.cese > limite)
        for m in miembros
    )


# --- Alta del comité -------------------------------------------------------------------


def anios_del_comite(tipo: str, pedidos: int | None) -> int | None:
    regla = TIPOS[tipo]
    if regla.fijo is not None and pedidos not in (None, regla.fijo):
        raise Rechazo(
            422, "PERIODO_NO_ADMITIDO", "La norma fija el período de este comité."
        )
    if regla.sin_fin and pedidos is not None:
        raise Rechazo(
            422, "PERIODO_NO_ADMITIDO", "Los cargos de control no tienen período."
        )
    if regla.anios_obligatorios and pedidos is None:
        raise Rechazo(422, "PERIODO_REQUERIDO", "Indique los años del período.")
    return regla.fijo or pedidos


# --- Alta de un integrante -------------------------------------------------------------


def _funcion_no_admitida(mensaje: str) -> Rechazo:
    return Rechazo(422, "FUNCION_NO_ADMITIDA", mensaje)


def exigir_funcion(comite: Comite, funcion: str, calidad: str) -> None:
    if funcion not in TIPOS[comite.tipo].funciones:
        raise _funcion_no_admitida("Ese comité no tiene esa función.")
    if calidad == SUPLENTE and (comite.tipo, funcion) not in SUPLENTES:
        raise _funcion_no_admitida("Esa función no admite suplente.")
    if calidad == DELEGADO and comite.tipo != "Cumplimiento":
        raise _funcion_no_admitida("Solo el Comité de Cumplimiento admite delegados.")


def exigir_fechas(calidad: str, desde: date, hasta: date | None, hoy: date) -> None:
    """Antes de operar con las fechas."""
    if not PRIMER_DIA <= desde <= hoy:
        raise Rechazo(
            422,
            "FECHAS_INCOHERENTES",
            "La fecha de inicio debe estar entre el 01/01/2000 y hoy.",
        )
    if (
        calidad == DELEGADO
        and hasta is not None
        and hasta > gobierno.sumar_anios(desde, MAX_ANIOS_DELEGACION)
    ):
        raise Rechazo(
            422,
            "FECHAS_INCOHERENTES",
            "Una delegación dura como máximo cuatro años.",
        )


def fin_de_periodo(
    comite: Comite, funcion: str, calidad: str, desde: date, hasta: date | None
) -> date | None:
    """El `hasta` que se guarda: el dado o el que sale del período del comité."""
    incoherente = None
    regla = TIPOS[comite.tipo]
    sin_fin = regla.sin_fin or (comite.tipo == "BuenGobierno" and funcion == GERENTE)
    if hasta is not None and hasta <= desde:
        incoherente = "El fin debe ser posterior al inicio."
    elif calidad == DELEGADO:
        if hasta is None:
            incoherente = "Una delegación necesita su fecha de fin."
    elif sin_fin:
        if hasta is not None:
            incoherente = "Esa función no tiene fecha de fin."
    elif comite.anios is not None:
        tope = gobierno.sumar_anios(desde, comite.anios)
        if hasta is None:
            hasta = tope
        elif hasta > tope:
            incoherente = "El fin supera el período del comité."
    if incoherente:
        raise Rechazo(422, "FECHAS_INCOHERENTES", incoherente)
    return hasta


def exigir_titular(nuevo: Integrante, titular: Integrante | None) -> None:
    if nuevo.calidad == TITULAR:
        if nuevo.id_titular is not None:
            raise Rechazo(
                422, "DATOS_INCOHERENTES", "Un titular no reemplaza a otra persona."
            )
        return
    if nuevo.puesto is not None:
        raise Rechazo(
            422, "DATOS_INCOHERENTES", "El puesto corresponde solo a un titular."
        )
    if (
        titular is None
        or titular.calidad != TITULAR
        or titular.id_comite != nuevo.id_comite
        or titular.funcion != nuevo.funcion
        or not titular.ocupa(nuevo.desde)
    ):
        raise Rechazo(
            422,
            "TITULAR_REQUERIDO",
            "Indique un titular de la misma función que ejerza en esa fecha.",
        )


# Clave de una persona -> todas las que son ella (cliente y usuario enlazados)
Claves = Mapping[str, frozenset[str]]


def _la_misma(persona: str, claves: Claves) -> frozenset[str]:
    return claves.get(persona, frozenset({persona}))


def filas_del_titular(
    id_titular: int | None, integrantes: Iterable[Integrante], claves: Claves
) -> frozenset[int | None]:
    """Las filas de titular de esa persona en esa función: sus suplentes lo siguen
    siendo aunque se renueve."""
    todos = list(integrantes)
    titular = next((t for t in todos if t.id == id_titular), None)
    if titular is None:
        return frozenset({id_titular})
    suyas = _la_misma(titular.persona, claves)
    return frozenset(
        t.id
        for t in todos
        if t.id_comite == titular.id_comite
        and t.funcion == titular.funcion
        and t.calidad == TITULAR
        and t.persona in suyas
    )


def _simultaneos(nuevo: Integrante, otros: Sequence[Integrante]) -> int:
    """El mayor número de `otros` a la vez mientras dura `nuevo`."""
    suyos = [o for o in otros if o.coincide(nuevo)]
    dias = {nuevo.desde} | {o.desde for o in suyos if o.desde > nuevo.desde}
    return max(sum(o.ocupa(d) for o in suyos) for d in dias)


def _sin_lugar(
    ocupan: Sequence[Integrante], pendientes: frozenset[int], rechazo: Rechazo
) -> Rechazo:
    """Si quien ocupa ya no debería, el rechazo dice qué hacer."""
    if any(i.id in pendientes for i in ocupan):
        return Rechazo(
            409,
            "SALIDA_PENDIENTE",
            "Registre antes la salida de quien ocupa ese puesto.",
        )
    return rechazo


def exigir_cupo(
    comite: Comite,
    nuevo: Integrante,
    integrantes: Iterable[Integrante],
    pendientes: frozenset[int] = frozenset(),
    claves: Claves | None = None,
) -> None:
    integrantes = list(integrantes)
    del_titular = filas_del_titular(nuevo.id_titular, integrantes, claves or {})
    # Cada función de Cumplimiento tiene un titular: su delegado es uno por función
    mismos = [
        i
        for i in integrantes
        if i.id_comite == comite.id
        and i.funcion == nuevo.funcion
        and i.calidad == nuevo.calidad
        and (nuevo.calidad != SUPLENTE or i.id_titular in del_titular)
    ]
    if nuevo.calidad == TITULAR:
        cupo = TIPOS[comite.tipo].funciones[nuevo.funcion]
    elif nuevo.calidad == SUPLENTE:
        cupo = SUPLENTES[(comite.tipo, nuevo.funcion)]
    else:
        cupo = 1
    if _simultaneos(nuevo, mismos) >= cupo:
        raise _sin_lugar(
            [i for i in mismos if i.coincide(nuevo)],
            pendientes,
            Rechazo(409, "CUPO_LLENO", "No quedan puestos libres para esa función."),
        )


def exigir_puesto(
    comite: Comite,
    nuevo: Integrante,
    integrantes: Iterable[Integrante],
    pendientes: frozenset[int] = frozenset(),
) -> None:
    if nuevo.puesto is None:
        return
    if nuevo.puesto == PRESIDENTE:
        if comite.tipo in PRESIDE_VOCAL and nuevo.funcion != VOCAL_ADMINISTRACION:
            raise Rechazo(
                422,
                "PRESIDE_EL_VOCAL",
                "Este comité lo preside el vocal del Consejo de Administración.",
            )
        if not con_voto(comite.tipo, nuevo.funcion):
            raise Rechazo(
                422, "DATOS_INCOHERENTES", "Solo puede presidir quien tiene voto."
            )
    elif comite.tipo == "Riesgos" and nuevo.funcion != "Riesgos":
        raise Rechazo(
            422,
            "DATOS_INCOHERENTES",
            "En este comité el secretario es quien cumple la función de Riesgos.",
        )
    ocupado = [
        i for i in integrantes if i.id_comite == comite.id and i.puesto == nuevo.puesto
    ]
    if _simultaneos(nuevo, ocupado):
        raise _sin_lugar(
            [i for i in ocupado if i.coincide(nuevo)],
            pendientes,
            Rechazo(409, "PUESTO_OCUPADO", "Ese puesto ya está ocupado."),
        )


def por_renovar(
    nuevo: Integrante, persona: Persona, integrantes: Iterable[Integrante]
) -> list[Integrante]:
    """Las filas vencidas y sin salida que esta alta renueva."""
    return [
        i
        for i in integrantes
        if i.id_comite == nuevo.id_comite
        and i.persona in persona.claves
        and i.funcion == nuevo.funcion
        and i.calidad == nuevo.calidad
        and i.cese is None
        and i.vencido(nuevo.desde)
    ]


def exigir_reapertura(
    comites: Mapping[int, Comite],
    reabierto: Integrante,
    integrantes: Iterable[Integrante],
    claves: Claves,
) -> None:
    """Si la renovación se anula, la fila que cerró tiene que seguir cabiendo."""
    otros = [i for i in integrantes if i.id != reabierto.id]
    comite = comites[reabierto.id_comite]
    persona = Persona(_la_misma(reabierto.persona, claves), False, False)
    try:
        exigir_una_vez(reabierto, persona, otros)
        exigir_secretaria(comites, reabierto, persona, otros)
        exigir_cupo(comite, reabierto, otros, claves=claves)
        exigir_puesto(comite, reabierto, otros)
    except Rechazo:
        raise Rechazo(
            409,
            "ANULACION_NO_PERMITIDA",
            "El período anterior ya no cabe: anule antes el registro que ocupa "
            "su lugar.",
        ) from None


def exigir_una_vez(
    nuevo: Integrante, persona: Persona, integrantes: Iterable[Integrante]
) -> None:
    if any(
        i.id_comite == nuevo.id_comite
        and i.persona in persona.claves
        and i.coincide(nuevo)
        for i in integrantes
    ):
        raise Rechazo(
            409,
            "PERSONA_YA_INTEGRA",
            "La persona ya integra ese comité en esas fechas.",
        )


def exigir_condiciones(comite: Comite, nuevo: Integrante, persona: Persona) -> None:
    """Lo que la función y el comité exigen de la persona."""
    if nuevo.funcion == "Socio" and not (
        persona.es_cliente and nuevo.persona.startswith("cliente:")
    ):
        raise Rechazo(422, "REQUIERE_CLIENTE", "Esa función es para un cliente.")
    cargos = CARGO_DE_FUNCION.get(nuevo.funcion)
    if cargos and not cargos & persona.cargos:
        raise Rechazo(
            409,
            "REQUIERE_CARGO",
            "La persona no ocupa en esa fecha el cargo que exige la función.",
        )
    if cargo_incompatible(comite, persona):
        raise Rechazo(
            409, "INCOMPATIBLE", "La persona tiene un cargo incompatible con el comité."
        )
    if rol_incompatible(nuevo.funcion, persona):
        raise Rechazo(
            409,
            "ROL_INCOMPATIBLE",
            "La persona tiene un rol que puede captar o colocar, "
            "incompatible con esa función.",
        )


def cargo_incompatible(comite: Comite, persona: Persona) -> bool:
    fijos = INCOMPATIBLES_FIJOS.get(comite.tipo, frozenset())
    suyos = set(persona.tenidos) | ({EMPLEADO} if persona.es_personal else set())
    if VOCAL in fijos and persona.fue_vocal:
        suyos.add(VOCAL)
    return bool((fijos | comite.incompatibles) & suyos)


def rol_incompatible(funcion: str, persona: Persona) -> bool:
    return funcion in FUNCIONES_SIN_CAJA_NI_CREDITO and bool(
        persona.roles & ROLES_CAJA_CREDITO
    )


def exigir_reeleccion(
    comite: Comite,
    nuevo: Integrante,
    persona: Persona,
    integrantes: Iterable[Integrante],
    hoy: date,
) -> None:
    """Dos períodos seguidos como máximo, donde la norma lo limita. Cada uno dura al
    menos lo previsto y, si se alargó, hasta su salida o hasta hoy."""
    if not TIPOS[comite.tipo].una_reeleccion or nuevo.calidad != TITULAR:
        return
    assert comite.anios is not None  # nosec B101 - el período de estos es fijo

    def periodo(i: Integrante) -> gobierno.Periodo:
        assert i.hasta is not None and comite.anios is not None  # nosec B101
        return gobierno.Periodo(i.desde, max(i.hasta, i.cese or hoy), comite.anios)

    anteriores = [
        periodo(i)
        for i in integrantes
        if i.id_comite == comite.id
        and i.persona in persona.claves
        and i.calidad == TITULAR
        and i.desde != i.cese
    ]
    if gobierno.serie_de(periodo(nuevo), anteriores)[1] > gobierno.MAX_PERIODOS:
        raise Rechazo(
            409,
            "REELECCION_NO_PERMITIDA",
            "Ya cumplió dos períodos seguidos: debe pasar un período completo.",
        )


def exigir_secretaria(
    comites: Mapping[int, Comite],
    nuevo: Integrante,
    persona: Persona,
    integrantes: Iterable[Integrante],
) -> None:
    """El secretario de Cumplimiento no es el oficial titular ni el suplente."""

    def secretario(i: Integrante) -> bool:
        return comites[i.id_comite].tipo == "Cumplimiento" and (
            i.funcion == "Secretaria" or i.puesto == SECRETARIO
        )

    def oficial(i: Integrante) -> bool:
        return i.funcion == "OficialCumplimiento"

    es_secretario, es_oficial = secretario(nuevo), oficial(nuevo)
    if (es_secretario and es_oficial) or any(
        i.persona in persona.claves
        and i.id_comite in comites
        and i.coincide(nuevo)
        and (es_secretario and oficial(i) or es_oficial and secretario(i))
        for i in integrantes
    ):
        raise Rechazo(
            409,
            "SECRETARIO_INCOMPATIBLE",
            "El secretario de Cumplimiento no puede ser el oficial titular o suplente.",
        )


# --- Lectura ---------------------------------------------------------------------------


def delegado_sin_titular(
    i: Integrante, integrantes: Sequence[Integrante], fecha: date, claves: Claves
) -> bool:
    """Su titular salió y no sigue en el puesto con una renovación."""
    if i.calidad != DELEGADO:
        return False
    titular = next((t for t in integrantes if t.id == i.id_titular), None)
    if titular is None or titular.cese is None or titular.cese > fecha:
        return False
    return not any(
        t.id_comite == titular.id_comite
        and t.funcion == titular.funcion
        and t.calidad == TITULAR
        and t.persona in _la_misma(titular.persona, claves)
        and t.ocupa(fecha)
        for t in integrantes
    )


def estado(i: Integrante, sin_cargo: bool, fecha: date) -> str:
    if sin_cargo:
        return "SinCargo"
    return "PeriodoVencido" if i.vencido(fecha) else "Vigente"


def avisos(
    comites: Sequence[Comite],
    integrantes: Sequence[Integrante],
    sin_cargo: frozenset[int],
    no_comprobados: frozenset[int],
    segmento: int | None,
    fecha: date,
    incompatibles: frozenset[int] = frozenset(),
    claves: Claves | None = None,
) -> list[Aviso]:
    """Avisos y no rechazos: los integrantes se registran de uno en uno."""
    salida: list[Aviso] = []
    visibles = [i for i in integrantes if i.ocupa(fecha)]
    tipos = {c.tipo for c in comites}
    salida += [
        Aviso("COMITE_FALTANTE", None, None, {"tipo": t})
        for t in _OBLIGATORIOS
        if t not in tipos
    ]
    for comite in comites:
        suyos = [i for i in visibles if i.id_comite == comite.id]
        # Quien perdió el cargo ya no completa la integración
        titulares = [i for i in suyos if i.calidad == TITULAR and i.id not in sin_cargo]
        requeridas = (
            dict.fromkeys(_CONTROL_REQUERIDO, 1)
            if comite.tipo == "Control"
            else TIPOS[comite.tipo].funciones
        )
        for funcion, minimo in requeridas.items():
            actual = sum(i.funcion == funcion for i in titulares)
            if actual < minimo:
                salida.append(
                    Aviso(
                        "COMPOSICION_INCOMPLETA",
                        comite.id,
                        None,
                        {"funcion": funcion, "actual": actual, "minimo": minimo},
                    )
                )
        for t in titulares:
            minimo = SUPLENTES.get((comite.tipo, t.funcion), 0)
            suyas = filas_del_titular(t.id, integrantes, claves or {})
            actual = sum(
                i.calidad == SUPLENTE
                and i.id_titular in suyas
                and i.id not in sin_cargo
                for i in suyos
            )
            if actual < minimo:
                salida.append(
                    Aviso(
                        "SUPLENTES_INCOMPLETOS",
                        comite.id,
                        t.id,
                        {"actual": actual, "minimo": minimo},
                    )
                )
        for i in suyos:
            if i.vencido(fecha):
                salida.append(
                    Aviso("PERIODO_VENCIDO", comite.id, i.id, {"hasta": i.hasta})
                )
            if i.id in sin_cargo:
                salida.append(
                    Aviso("SIN_CARGO", comite.id, i.id, {"funcion": i.funcion})
                )
            if i.id in no_comprobados and comite.tipo == "Elecciones":
                salida.append(Aviso("EMPLEO_NO_COMPROBADO", comite.id, i.id, {}))
            if i.id in incompatibles:
                salida.append(Aviso("INCOMPATIBLE_SOBREVENIDO", comite.id, i.id, {}))
    return salida + _avisos_de_riesgos(comites, visibles, segmento)


def _avisos_de_riesgos(
    comites: Sequence[Comite], visibles: Sequence[Integrante], segmento: int | None
) -> list[Aviso]:
    """K-RIE-05."""
    if segmento not in (1, 2, 3):
        return []
    salida = []
    parametros = {"segmento": segmento}
    if not any(c.tipo == "Riesgos" for c in comites):
        salida.append(Aviso("COMITE_RIESGOS_FALTANTE", None, None, parametros))
    funcion, codigo = (
        ("AdministradorRiesgos", "ADMINISTRADOR_RIESGOS_FALTANTE")
        if segmento == 3
        else ("ResponsableUnidadRiesgos", "RESPONSABLE_UNIDAD_FALTANTE")
    )
    control = next((c for c in comites if c.tipo == "Control"), None)
    if not any(
        control is not None and i.id_comite == control.id and i.funcion == funcion
        for i in visibles
    ):
        salida.append(Aviso(codigo, control.id if control else None, None, parametros))
    return salida
