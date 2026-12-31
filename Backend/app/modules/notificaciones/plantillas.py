"""Plantillas de avisos: eventos, variables, reglas del texto y composición (NOT-I02).

Sin motor de plantillas: solo se reemplaza `{{variable}}` por su valor, en una pasada. Un
valor que contenga llaves queda como texto y nada se evalúa (ASVS 1.3.7).
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from itertools import pairwise
from typing import Literal, get_args

from app.modules.notificaciones.modelos import (
    Aviso,
    Canal,
    Categoria,
    en_una_linea,
    ocultar_tarjetas,
    unidades,
)

Segmento = Literal["TODOS", "NATURAL", "JURIDICO"]
SEGMENTOS: tuple[Segmento, ...] = get_args(Segmento)
# Lo que el cliente nunca puede desactivar (K-CNS-36, K-FIR-20)
OBLIGATORIAS: frozenset[Categoria] = frozenset({"SEGURIDAD", "OPERACION", "COBRANZA"})

MAX_SMS = 450
PROTECCION = "Nunca le pediremos sus claves ni códigos de seguridad."
_VARIABLE = re.compile(r"\{\{ *([a-z_]{1,30}) *\}\}")

# Variable: (qué es, valor de ejemplo para la vista previa)
_COMUNES: dict[str, tuple[str, str]] = {
    "nombre": ("Nombre del cliente", "María Pérez"),
    "institucion": ("Nombre de la cooperativa", "Cooperativa de ejemplo"),
    "detalle": (
        "Texto que genera el sistema con los datos del hecho",
        "Se actualizó la información de su registro.",
    ),
    "canal_reporte": (
        "Cómo comunicarse con la cooperativa para reportar o suspender",
        "comuníquese con Cooperativa de ejemplo al teléfono 022345678",
    ),
    "proteccion": (
        "Recuerda que la cooperativa nunca pide claves",
        PROTECCION,
    ),
    "baja": (
        "Cómo dejar de recibir estos avisos",
        (
            "Para dejar de recibir estos avisos, comuníquese con Cooperativa de "
            "ejemplo al teléfono 022345678."
        ),
    ),
}
_PROPIAS: dict[str, tuple[str, str]] = {
    "monto": ("Valor en dólares", "20,00 dólares"),
    "cuenta": ("Últimos cuatro dígitos de la cuenta", "terminada en 4567"),
    "fecha": ("Fecha y hora del hecho", "28/12/2026 a las 10:30"),
    "referencia": ("Número de comprobante", "000123"),
    "fecha_vencimiento": ("Fecha de vencimiento", "05/01/2027"),
    "numero_cuota": ("Número de la cuota", "3"),
}


@dataclass(frozen=True)
class Evento:
    codigo: str
    nombre: str
    categoria: Categoria
    propias: tuple[str, ...] = ()
    # Las que su texto no puede omitir
    exigidas: tuple[str, ...] = ()

    @property
    def variables(self) -> dict[str, tuple[str, str]]:
        return _COMUNES | {v: _PROPIAS[v] for v in self.propias}


_MOVIMIENTO = ("monto", "cuenta", "fecha", "referencia")
# Una operación rechazada puede no tener comprobante (K-CAN-27, K-CAN-20)
_RECHAZO = ("monto", "cuenta", "fecha")
_CUOTA = ("monto", "fecha_vencimiento", "numero_cuota")
EVENTOS: dict[str, Evento] = {
    e.codigo: e
    for e in (
        *(
            Evento(codigo, nombre, "OPERACION", _MOVIMIENTO, exigidas)
            for codigo, nombre, exigidas in (
                ("MOVIMIENTO_DEBITO", "Débito o retiro", _MOVIMIENTO),
                ("MOVIMIENTO_CREDITO", "Dinero recibido", _MOVIMIENTO),
                ("MOVIMIENTO_REVERSO", "Reverso", _MOVIMIENTO),
                ("OPERACION_RECHAZADA", "Operación rechazada", _RECHAZO),
            )
        ),
        Evento("PIN_CAMBIADO", "Cambio de clave de la tarjeta", "SEGURIDAD"),
        Evento("AUTORIZADO_AGREGADO", "Persona autorizada agregada", "SEGURIDAD"),
        Evento("AUTORIZADO_RETIRADO", "Persona autorizada retirada", "SEGURIDAD"),
        Evento("CUPO_CAMBIADO", "Cambio de límites de la cuenta", "SEGURIDAD"),
        Evento("DATOS_CAMBIADOS", "Cambio de datos del cliente", "SEGURIDAD"),
        Evento("CUOTA_VENCIDA", "Cuota vencida", "COBRANZA", _CUOTA),
        Evento("CUOTA_POR_VENCER", "Recordatorio de cuota", "INFORMATIVO", _CUOTA),
        Evento("DOCUMENTO_VENCIDO", "Documento vencido", "INFORMATIVO"),
        Evento("TARJETA_VENCIDA", "Tarjeta vencida", "INFORMATIVO"),
        Evento("CAMPANA_COMERCIAL", "Promoción o campaña", "COMERCIAL"),
    )
}


def admite_preferencias(evento: str, categoria: str) -> bool:
    """El catálogo manda: un evento obligatorio no se filtra aunque llegue mal clasificado."""
    conocido = EVENTOS.get(evento)
    return categoria not in OBLIGATORIAS and (
        conocido is None or conocido.categoria not in OBLIGATORIAS
    )


# --- Reglas del texto --------------------------------------------------------------

_ENLACE = re.compile(r"://|www\.", re.IGNORECASE)
_CORREO = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_CON_PUNTOS = re.compile(r"[\w.-]+")
_TERMINACION = re.compile(
    r"[\w-]\.(?:com|net|org|ec|info|link|ly|io|app|me|co)\b", re.IGNORECASE
)
_ABREVIADAS = frozenset({"p.ej", "cta.cte", "ee.uu", "ff.aa", "rr.hh"})
_UNION = "\u200d"
_PIDE = re.compile(
    r"(?P<antes>\b\w+\s+)?(?:(?:nos|les?|te|me)\s+){0,2}"
    r"\b(?:(?:ingres|envi|compart|digit|escrib|respond|confirm|proporcion|entreg|indiqu"
    r"|digan|mand|facilit|revel|remit|reenvi|introduzc|valid|actualic|inform|dict[ae])\w*"
    r"|d[ae]me|denme|denn?os|dime|dinos|digame|pasen?os|paseme"
    r"|cuent[ae]nos|cuent[ae]me|(?:necesit|solicit)amos(?!\s+que\b))\b"
    r"[^.!?\n]*?\b(?:clave|contrasena|pin|codigo|cvv|token|otp)s?\b"
)
_NIEGA = frozenset({"no", "ni", "nunca", "jamas"})
_SIMBOLO = re.compile(r"[$#%&*+=<>|~^@/\\€]")
_SIGLA = re.compile(r"\b[A-ZÁÉÍÓÚÑ]{2,}\b")
_ABREVIATURA = re.compile(
    r"\b\w{1,6}\.(?=[ ]+[a-záéíóúñ0-9])|\b(?:cta|trx|ref|nro|num|tel|usd|atte)\b",
    re.IGNORECASE,
)
# La cobranza puede advertir acciones legales, no amenazar ni exponer a la persona
_AMENAZA = re.compile(
    r"\b(?:carcel|prision|pres[oa]|deten\w+|policia|publicar\w*|familiar\w*"
    r"|vecin\w+|empleador\w*|jefe|moros[oa]|estafador\w*|sinverguenza)\b"
)


def _sin_tildes(texto: str) -> str:
    base = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in base if not unicodedata.combining(c))


def _es_dominio(palabra: str) -> bool:
    """Una palabra pegada a otra tras un punto: «coop.fin.ec», «Premios.Shop».

    «S.A.», «a.m.», «28.12.2026», «EE.UU.» y «tarifas.pdf» no. «cuota.Gracias» sí: no se
    distingue de un dominio, y basta un espacio para corregirlo.
    """
    if _TERMINACION.search(palabra):
        return True
    limpia = palabra.strip(".-").lower()
    partes = limpia.split(".")
    if limpia in _ABREVIADAS or (len(partes) == 2 and partes[1] == "pdf"):
        return False
    return any(
        anterior and len(parte) > 1 and parte[:2].isalpha()
        for anterior, parte in pairwise(partes)
    )


def _lleva_enlace(texto: str) -> bool:
    # NFKC: un punto o una letra de ancho completo también forman un enlace
    texto = _CORREO.sub(" ", unicodedata.normalize("NFKC", texto))
    return _ENLACE.search(texto) is not None or any(
        _es_dominio(p) for p in _CON_PUNTOS.findall(texto)
    )


def _lleva_invisibles(texto: str) -> bool:
    """Caracteres de formato (Cf). El de unión se admite solo entre dos emojis."""

    def emoji(c: str) -> bool:
        # Símbolo, tono de piel o selector de presentación
        return unicodedata.category(c) in ("So", "Sk", "Sm") or c == "\ufe0f"

    return any(
        unicodedata.category(c) == "Cf"
        and not (
            c == _UNION
            and 0 < n < len(texto) - 1
            and emoji(texto[n - 1])
            and emoji(texto[n + 1])
        )
        for n, c in enumerate(texto)
    )


def _pide_secreto(texto: str) -> bool:
    texto_nfc = unicodedata.normalize("NFC", texto)
    return any(
        (m["antes"] or "").strip() not in _NIEGA
        # «dé» pide; sin la tilde se confundiría con la preposición
        for m in _PIDE.finditer(
            _sin_tildes(re.sub(r"\bdé\b", "deme", texto_nfc, flags=re.IGNORECASE))
        )
    )


def revisar(evento: Evento, canal: Canal, asunto: str, cuerpo: str) -> list[str]:
    """Lo que impide guardar la plantilla. Lista vacía: cumple."""
    faltas: list[str] = []
    todo = f"{asunto}\n{cuerpo}"
    usadas = set(_VARIABLE.findall(todo))
    # El texto fijo, sin variables, para revisar lo que escribió la persona
    fijo = _VARIABLE.sub(" ", todo)
    if usadas - evento.variables.keys() or "{" in fijo or "}" in fijo:
        faltas.append("Use solo las variables de este evento, entre llaves dobles.")
    if _lleva_invisibles(todo):
        faltas.append("El texto tiene caracteres invisibles; escríbalo de nuevo.")
    # Una variable cuenta como una palabra: «{{institucion}}.shop» también es un enlace
    if _lleva_enlace(_VARIABLE.sub("x", todo)):
        faltas.append(
            "El texto no puede llevar enlaces ni páginas web. Si no lo es, deje un "
            "espacio después del punto."
        )
    if ocultar_tarjetas(fijo) != fijo:
        faltas.append("El texto no puede llevar un número de tarjeta completo.")
    if _pide_secreto(fijo):
        faltas.append("El texto no puede pedir claves ni códigos.")
    if canal == "SMS" and len(cuerpo) > MAX_SMS:
        faltas.append(f"Un SMS admite como máximo {MAX_SMS} caracteres.")
    en_cuerpo = set(_VARIABLE.findall(cuerpo))
    if evento.categoria in OBLIGATORIAS and "canal_reporte" not in en_cuerpo:
        faltas.append("Incluya {{canal_reporte}}: dónde reportar o suspender.")
    if faltan := [v for v in evento.exigidas if v not in en_cuerpo]:
        lista = ", ".join(f"{{{{{v}}}}}" for v in faltan)
        faltas.append(f"Incluya los datos del movimiento: {lista}.")
    # {{detalle}} ya trae la frase (K-CAN-27)
    if (
        evento.codigo.startswith("MOVIMIENTO_")
        and "detalle" not in en_cuerpo
        and "transaccion exitosa" not in " ".join(_sin_tildes(cuerpo).split())
    ):
        faltas.append("Incluya la frase «transacción exitosa» o {{detalle}}.")
    if evento.categoria == "SEGURIDAD" and "proteccion" not in en_cuerpo:
        faltas.append("Incluya {{proteccion}}: nunca se piden claves.")
    if evento.categoria not in OBLIGATORIAS and "baja" not in en_cuerpo:
        faltas.append("Incluya {{baja}}: cómo dejar de recibir estos avisos.")
    if evento.categoria == "OPERACION" and (
        _SIMBOLO.search(fijo) or _SIGLA.search(fijo) or _ABREVIATURA.search(fijo)
    ):
        faltas.append(
            "Escriba palabras completas, sin símbolos, siglas ni abreviaturas."
        )
    if evento.categoria == "COBRANZA" and _AMENAZA.search(_sin_tildes(fijo)):
        faltas.append("La cobranza no puede amenazar ni involucrar a terceros.")
    return faltas


# --- Composición -------------------------------------------------------------------


# Por qué no se usó una plantilla vigente (EnvioComposicion.MotivoSinPlantilla)
Fallo = Literal["DATOS_INCOMPLETOS", "SMS_DEMASIADO_LARGO"]
FALLOS: tuple[Fallo, ...] = get_args(Fallo)


@dataclass(frozen=True)
class Contenido:
    id_version: int
    asunto: str
    texto: str


@dataclass(frozen=True)
class Contexto:
    nombre: str
    institucion: str
    telefono: str | None


def dinero(monto: Decimal) -> str:
    """1234.5 -> "1.234,50 dólares": sin símbolos (K-CNS-36)."""
    texto = f"{monto:,.2f}".translate(str.maketrans(",.", ".,"))
    return f"{texto} dólares"


def texto_del_sistema(aviso: Aviso) -> str:
    """Un aviso de seguridad recuerda que nunca se piden claves, si cabe (K-SEG-162)."""
    if aviso.categoria != "SEGURIDAD":
        return aviso.texto
    completo = f"{aviso.texto.rstrip()} {PROTECCION}"
    return completo if unidades(completo) <= 2000 else aviso.texto


def valores(aviso: Aviso, contexto: Contexto) -> dict[str, str]:
    contacto = f"comuníquese con {contexto.institucion.rstrip('.')}"
    if contexto.telefono:
        contacto += f" al teléfono {contexto.telefono}"
    datos = {k: en_una_linea(v) for k, v in aviso.datos.items()}
    if aviso.monto is not None:
        datos["monto"] = dinero(aviso.monto)
    return datos | {
        "nombre": en_una_linea(contexto.nombre),
        "institucion": en_una_linea(contexto.institucion),
        "detalle": en_una_linea(aviso.texto),
        "canal_reporte": en_una_linea(contacto),
        "proteccion": PROTECCION,
        "baja": f"Para dejar de recibir estos avisos, {en_una_linea(contacto)}.",
    }


def reemplazar(texto: str, datos: Mapping[str, str]) -> str:
    """En una sola pasada. KeyError si falta un dato: no se envía un texto a medias."""
    return _VARIABLE.sub(lambda m: datos[m[1]], texto)


def componer(
    id_version: int, canal: Canal, asunto: str, cuerpo: str, datos: Mapping[str, str]
) -> Contenido | Fallo:
    """El contenido o por qué no se usa la plantilla. Nunca corta el texto."""
    if any(not datos.get(v) for v in _VARIABLE.findall(asunto + cuerpo)):
        return "DATOS_INCOMPLETOS"
    titulo = ocultar_tarjetas(en_una_linea(reemplazar(asunto, datos)))[:150]
    texto = ocultar_tarjetas(reemplazar(cuerpo, datos))
    if canal == "SMS" and len(texto) > MAX_SMS:
        return "SMS_DEMASIADO_LARGO"
    if unidades(texto) > 2000 or unidades(titulo) > 150:
        return "DATOS_INCOMPLETOS"
    return Contenido(id_version, titulo, texto)


def ejemplo(evento: Evento, asunto: str, cuerpo: str) -> tuple[str, str]:
    """La vista previa: datos inventados. Una variable desconocida queda a la vista."""
    datos = {k: v[1] for k, v in evento.variables.items()}

    def poner(texto: str) -> str:
        return _VARIABLE.sub(lambda m: datos.get(m[1], m[0]), texto)

    return poner(asunto), poner(cuerpo)


def elegir(
    filas: Iterable[Mapping[str, object]], segmento: str
) -> dict[Canal, Mapping[str, object]]:
    """La vigente de cada canal: primero la del segmento de la persona, luego la general."""
    elegidas: dict[Canal, Mapping[str, object]] = {}
    for fila in filas:
        canal: Canal = fila["Canal"]  # type: ignore[assignment]
        if canal not in elegidas or fila["Segmento"] == segmento:
            elegidas[canal] = fila
    return elegidas
