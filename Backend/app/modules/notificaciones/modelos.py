"""Aviso que pide otro módulo y decisiones del despacho que no tocan la base (NOT-I01)."""

import hashlib
import json
import re
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

Canal = Literal["APP", "SMS", "CORREO", "WHATSAPP"]
Categoria = Literal["SEGURIDAD", "OPERACION", "INFORMATIVO", "COBRANZA", "COMERCIAL"]
Relacion = Literal["DEUDOR", "CODEUDOR", "GARANTE"]
EstadoEnvio = Literal[
    "Pendiente", "EnCurso", "Entregado", "Parcial", "Fallido", "Omitido"
]
ResultadoIntento = Literal["EnCurso", "Entregado", "Fallido"]

# Sin orden guardado para la persona, el evento o la entidad
ORDEN_SOCIO: tuple[Canal, ...] = ("SMS", "CORREO", "WHATSAPP", "APP")
ORDEN_USUARIO: tuple[Canal, ...] = ("CORREO", "APP")

# Avisos de acceso, cambio de datos y transacciones: al menos dos vías distintas
_DOS_VIAS = ("SEGURIDAD", "OPERACION")

# Agotados todos los canales se espera y se repite; tras la última espera, termina
ESPERAS_RONDA = (timedelta(minutes=5), timedelta(minutes=30))

_CODIGO = re.compile(r"[A-Z0-9_]{1,40}")
_CLAVE = re.compile(r"[\x21-\x7e]{1,100}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_CONTROL_TEXTO = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u2028\u2029]")


def en_una_linea(texto: str) -> str:
    """Sin saltos ni caracteres de control: va en una cabecera del correo (ASVS 1.3.11)."""
    return " ".join(_CONTROL.sub(" ", texto).split())


def con_control(texto: str) -> bool:
    """Algún carácter de control que no sea un salto de línea."""
    return _CONTROL_TEXTO.search(texto) is not None


@dataclass(frozen=True)
class Aviso:
    """Un aviso para un socio (`id_cliente`) o un usuario interno (`id_usuario`).

    `clave` identifica el hecho que lo origina (p. ej. "RETIRO:123"): repetirla no crea
    otro envío. `texto` es el mensaje final, sin enlaces ni datos que no deban salir.
    """

    clave: str
    evento: str
    categoria: Categoria
    asunto: str
    texto: str
    id_cliente: int | None = None
    id_usuario: int | None = None
    relacion: Relacion | None = None
    version_plantilla: str | None = None

    def __post_init__(self) -> None:
        if not _CLAVE.fullmatch(self.clave) or not _CODIGO.fullmatch(self.evento):
            raise ValueError("La clave o el evento del aviso no son válidos.")
        if (self.id_cliente is None) == (self.id_usuario is None):
            raise ValueError("El aviso va a un socio o a un usuario, solo a uno.")
        if (self.categoria == "COBRANZA") != (self.relacion is not None):
            raise ValueError("Solo la cobranza indica la relación con la deuda.")
        if self.categoria == "COBRANZA" and self.id_cliente is None:
            raise ValueError("La cobranza solo va a un socio.")
        # Un salto de línea en el asunto permitiría inyectar cabeceras de correo
        if not 1 <= len(self.asunto.strip()) <= 150 or _CONTROL.search(self.asunto):
            raise ValueError("El asunto del aviso no es válido.")
        if not self.texto.strip() or _CONTROL_TEXTO.search(self.texto):
            raise ValueError("El texto del aviso no es válido.")
        # nvarchar cuenta unidades UTF-16, no caracteres
        if len(self.texto.encode("utf-16-le")) > 4000:
            raise ValueError("El texto del aviso supera los 2000 caracteres.")

    @property
    def vias(self) -> int:
        return 2 if self.categoria in _DOS_VIAS else 1

    @property
    def huella(self) -> bytes:
        contenido = json.dumps(
            [
                self.evento,
                self.categoria,
                self.id_cliente,
                self.id_usuario,
                self.relacion,
                self.asunto,
                self.texto,
                self.version_plantilla,
            ],
            ensure_ascii=True,
        )
        return hashlib.sha256(contenido.encode()).digest()


@dataclass(frozen=True)
class Intento:
    canal: Canal
    resultado: ResultadoIntento
    fin: datetime | None


@dataclass(frozen=True)
class Paso:
    """Qué toca ahora con un envío: probar `canales`, esperar hasta `proximo` o terminar."""

    canales: tuple[Canal, ...] = ()
    proximo: datetime | None = None
    estado: EstadoEnvio | None = None
    motivo: str | None = None
    nueva_ronda: bool = False


def espera(fallos: int) -> timedelta:
    """Espera creciente antes del siguiente reintento: 1, 2, 4... segundos."""
    return timedelta(seconds=2 ** (fallos - 1)) if fallos > 0 else timedelta()


def siguiente_paso(
    orden: Sequence[Canal],
    intentos: Sequence[Intento],
    *,
    vias: int,
    reintentos: int,
    rondas: int,
    ahora: datetime,
    con_contacto: AbstractSet[Canal],
) -> Paso:
    """Decide con la evidencia guardada, así un reinicio del proceso no pierde la cuenta.

    Usa a la vez tantos canales como vías falten. El que agota sus reintentos cede el
    lugar al siguiente del orden; el que ya entregó no se repite.
    """
    entregados = {i.canal for i in intentos if i.resultado == "Entregado"}
    if len(entregados) >= vias:
        return Paso(estado="Entregado")
    faltan = vias - len(entregados)
    candidatos: list[Canal] = [
        c for c in orden if c in con_contacto and c not in entregados
    ]
    if not candidatos:
        return (
            Paso(estado="Parcial", motivo="SIN_CANAL_ALTERNO")
            if entregados
            else Paso(estado="Fallido", motivo="SIN_CONTACTO")
        )
    por_ronda = reintentos + 1
    fallos: dict[Canal, list[datetime | None]] = {
        c: [i.fin for i in intentos if i.canal == c and i.resultado == "Fallido"]
        for c in candidatos
    }
    vivos: list[Canal] = [
        c for c in candidatos if len(fallos[c]) < por_ronda * (rondas + 1)
    ]
    if not vivos:
        if rondas < len(ESPERAS_RONDA):
            return Paso(
                proximo=ahora + ESPERAS_RONDA[rondas],
                motivo="CANALES_AGOTADOS",
                nueva_ronda=True,
            )
        return Paso(
            estado="Parcial" if entregados else "Fallido", motivo="CANALES_AGOTADOS"
        )
    listos: list[Canal] = []
    turnos: list[datetime] = []
    for canal in vivos[:faltan]:
        ultimo = max((f for f in fallos[canal] if f is not None), default=None)
        en_ronda = max(len(fallos[canal]) - por_ronda * rondas, 0)
        turno = ultimo + espera(en_ronda) if ultimo else ahora
        if turno <= ahora:
            listos.append(canal)
        else:
            turnos.append(turno)
    if listos:
        return Paso(canales=tuple(listos))
    return Paso(proximo=min(turnos))
