"""Qué avisos quiere recibir cada cliente y qué respeta el despacho (NOT-I02).

Solo filtra los informativos y comerciales. Seguridad, movimientos, cargos y cobranza
salen siempre (K-CNS-36, K-FIR-20).
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import Connection

from app.core.api.errors import problema
from app.modules.clientes.relaciones import edad_en, relacion_vigente
from app.modules.clientes.representacion_empresarial import regla_empresarial_vigente
from app.modules.notificaciones import plantillas_repository, repository
from app.modules.notificaciones import preferencias_repository as datos
from app.modules.notificaciones.canales import CANALES
from app.modules.notificaciones.modelos import DESFASE, Canal
from app.modules.notificaciones.plantillas import (
    EVENTOS,
    OBLIGATORIAS,
    admite_preferencias,
)

TipoEnvio = Literal["INFORMATIVO", "COMERCIAL"]
Accion = Literal["ALTA", "CONFIRMACION", "BAJA", "OPOSICION"]
Otorgante = Literal["TITULAR", "REPRESENTANTE"]
Medio = Literal["OFICINA", "TELEFONO", "CORREO", "APP", "WHATSAPP", "SMS"]

# Desde esta edad consiente el propio adolescente; antes, su tutor (K-DAT-20)
_EDAD_CONSENTIMIENTO = 15
# Lo comercial, de lunes a viernes. El cliente puede pedir otras horas (K-CNS-18)
_ABRE_COMERCIAL, _CIERRA_COMERCIAL = time(8), time(20)
_SABADO = 5

# Por cliente, tipo de envío y día. Basta con las altas: cada baja u oposición sigue a
# una, así que el historial queda acotado sin negar nunca una baja
MAX_ALTAS = 5

# Acción: desde qué estado se admite. Lo informativo nace activo; lo comercial exige que
# el cliente lo pida y luego lo confirme.
_PASOS: dict[TipoEnvio, dict[Accion, tuple[Accion | None, ...]]] = {
    "INFORMATIVO": {
        "ALTA": ("BAJA", "OPOSICION"),
        "BAJA": (None, "ALTA"),
        "OPOSICION": (None, "ALTA", "BAJA"),
    },
    "COMERCIAL": {
        "ALTA": (None, "BAJA", "OPOSICION"),
        "CONFIRMACION": ("ALTA",),
        "BAJA": ("ALTA", "CONFIRMACION"),
        "OPOSICION": (None, "ALTA", "CONFIRMACION", "BAJA"),
    },
}


@dataclass(frozen=True)
class Filtro:
    """Los canales que el cliente acepta ahora, o por qué no sale y hasta cuándo espera."""

    canales: frozenset[Canal] = frozenset(CANALES)
    motivo: str | None = None
    proximo: datetime | None = None


def activo(tipo: TipoEnvio, accion: str | None) -> bool:
    if tipo == "COMERCIAL":
        return accion == "CONFIRMACION"
    return accion not in ("BAJA", "OPOSICION")


def _en_ventana(hora: time, desde: time, hasta: time) -> bool:
    if desde < hasta:
        return desde <= hora < hasta
    return hora >= desde or hora < hasta  # cruza la medianoche


def _abre(ahora: datetime, desde: time, *, laborables: bool) -> datetime:
    """La próxima vez que empieza la ventana, en UTC."""
    local = ahora - DESFASE
    apertura = datetime.combine(local.date(), desde)
    while apertura <= local or (laborables and apertura.weekday() >= _SABADO):
        apertura += timedelta(days=1)
    return apertura + DESFASE


def filtrar(
    tipo: TipoEnvio,
    monto: Decimal | None,
    accion: str | None,
    preferencias: Mapping[Canal, Mapping[str, Any]],
    ahora: datetime,
) -> Filtro:
    """Decide sin tocar la base. `ahora` en UTC, como la base."""
    if not activo(tipo, accion):
        motivo = {
            None: "SIN_AUTORIZACION",
            "ALTA": "SIN_CONFIRMACION",
            "BAJA": "BAJA_DEL_CLIENTE",
            "OPOSICION": "BAJA_DEL_CLIENTE",
        }[accion]
        return Filtro(motivo=motivo)
    activos: list[Canal] = [
        c for c in CANALES if c not in preferencias or preferencias[c]["Activo"]
    ]
    if not activos:
        return Filtro(motivo="CANALES_DESACTIVADOS")
    alcanza: list[Canal] = [
        c
        for c in activos
        if monto is None
        or c not in preferencias
        or preferencias[c]["MontoMinimo"] is None
        or monto >= preferencias[c]["MontoMinimo"]
    ]
    if not alcanza:
        return Filtro(motivo="MONTO_MENOR_AL_MINIMO")
    comercial = tipo == "COMERCIAL"
    local = ahora - DESFASE
    dia_admitido = not comercial or local.weekday() < _SABADO
    abiertos: set[Canal] = set()
    esperas: list[datetime] = []
    for canal in alcanza:
        fila = preferencias.get(canal)
        if fila is not None and fila["HoraDesde"] is not None:
            desde, hasta = fila["HoraDesde"], fila["HoraHasta"]
        elif comercial:
            desde, hasta = _ABRE_COMERCIAL, _CIERRA_COMERCIAL
        else:
            abiertos.add(canal)
            continue
        if dia_admitido and _en_ventana(local.time(), desde, hasta):
            abiertos.add(canal)
        else:
            esperas.append(_abre(ahora, desde, laborables=comercial))
    if abiertos:
        return Filtro(canales=frozenset(abiertos))
    motivo = "FUERA_DE_HORARIO_COMERCIAL" if comercial else "FUERA_DE_HORARIO_PREFERIDO"
    return Filtro(motivo=motivo, proximo=min(esperas))


def para_envio(
    conn: Connection,
    *,
    evento: str,
    categoria: str,
    id_cliente: int | None,
    monto: Decimal | None,
    ahora: datetime,
) -> Filtro:
    if id_cliente is None or not admite_preferencias(evento, categoria):
        return Filtro()
    tipo: TipoEnvio = "COMERCIAL" if categoria == "COMERCIAL" else "INFORMATIVO"
    return filtrar(
        tipo,
        monto,
        datos.ultima_accion(conn, id_cliente, tipo),
        datos.preferencias(conn, id_cliente),
        ahora,
    )


# --- Administración ----------------------------------------------------------------


def _persona(conn: Connection, id_cliente: int) -> dict[str, Any]:
    fila = plantillas_repository.persona(conn, id_cliente)
    if fila is None:
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "No se encontró el cliente.")
    return fila


def nombre_de(fila: Mapping[str, Any]) -> str:
    razon = (fila["RazonSocial"] or "").strip()
    propio = f"{fila['Nombres'] or ''} {fila['Apellidos'] or ''}".strip()
    return (razon or propio) if es_juridico(fila) else (propio or razon)


def es_juridico(fila: Mapping[str, Any]) -> bool:
    return str(fila["TipoCliente"] or "").strip().upper().startswith("JUR")


def obtener(conn: Connection, id_cliente: int) -> dict[str, Any]:
    nombre = nombre_de(_persona(conn, id_cliente))
    filas = datos.preferencias(conn, id_cliente)
    # El horario y el mínimo son uno solo para todos los canales
    una = next(iter(filas.values()), None)
    acciones: dict[TipoEnvio, str | None] = {
        t: datos.ultima_accion(conn, id_cliente, t) for t in _PASOS
    }
    return {
        "id_cliente": id_cliente,
        "cliente": nombre,
        "canales": [c for c in CANALES if c not in filas or filas[c]["Activo"]],
        "hora_desde": una["HoraDesde"] if una else None,
        "hora_hasta": una["HoraHasta"] if una else None,
        "monto_minimo": una["MontoMinimo"] if una else None,
        "version": _version(filas),
        "suscripciones": [
            {
                "tipo": tipo,
                "activa": activo(tipo, accion),
                "ultima_accion": accion,
                "acciones": [a for a, desde in _PASOS[tipo].items() if accion in desde],
            }
            for tipo, accion in acciones.items()
        ],
        "historial": [
            {
                "tipo": h["TipoEnvio"],
                "accion": h["Accion"],
                "medio": h["Medio"],
                "referencia": h["Referencia"],
                "version_texto": h["VersionTexto"],
                "otorgante": h["Otorgante"],
                "registrado_utc": h["RegistradoUtc"],
            }
            for h in datos.historial(conn, id_cliente)
        ],
        "obligatorios": [
            {"evento": e.codigo, "nombre": e.nombre}
            for e in EVENTOS.values()
            if e.categoria in OBLIGATORIAS
        ],
    }


def _bloquear(conn: Connection, id_cliente: int) -> None:
    if not repository.bloquear_cobranza(conn, id_cliente):
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "No se encontró el cliente.")


def guardar(
    conn: Connection,
    id_cliente: int,
    *,
    canales: list[Canal],
    hora_desde: time | None,
    hora_hasta: time | None,
    monto_minimo: Decimal | None,
    por: int,
    version: str | None = None,
) -> dict[str, Any]:
    """Una fila por canal. Devuelve el antes y el después para la bitácora."""
    _bloquear(conn, id_cliente)
    filas = datos.preferencias(conn, id_cliente)
    if version is not None and version != _version(filas):
        raise problema(
            409,
            "PREFERENCIAS_CAMBIADAS",
            "Las preferencias cambiaron. Actualice la página antes de guardar.",
        )
    antes = _resumen(filas)
    for canal in CANALES:
        datos.guardar(
            conn,
            id_cliente,
            canal,
            {
                "Activo": canal in canales,
                "HoraDesde": hora_desde,
                "HoraHasta": hora_hasta,
                "MontoMinimo": monto_minimo,
                "ActualizadoPor": por,
            },
        )
    return {
        "antes": antes,
        "despues": _resumen(datos.preferencias(conn, id_cliente)),
    }


def _resumen(filas: Mapping[Canal, Mapping[str, Any]]) -> dict[str, Any]:
    una = next(iter(filas.values()), None)

    def texto(clave: str) -> str | None:
        return None if una is None or una[clave] is None else str(una[clave])

    return {
        "canales": [c for c in CANALES if c not in filas or filas[c]["Activo"]],
        "horaDesde": texto("HoraDesde"),
        "horaHasta": texto("HoraHasta"),
        "montoMinimo": texto("MontoMinimo"),
    }


def _version(filas: Mapping[Canal, Mapping[str, Any]]) -> str:
    """Huella de los canales, el horario y el mínimo; 100 y 100.00 son el mismo."""
    resumen = _resumen(filas)
    if resumen["montoMinimo"] is not None:
        resumen["montoMinimo"] = f"{Decimal(resumen['montoMinimo']):.2f}"
    return hashlib.sha256(json.dumps(resumen).encode()).hexdigest()


def _representante(
    conn: Connection, id_cliente: int, otorgante: Otorgante, hoy: date
) -> int | None:
    """Comprueba que autorice quien puede hacerlo. Devuelve el representante, si aplica.

    Una empresa con varios representantes registrados no tiene uno solo que guardar: quién
    firmó consta en el documento de respaldo.
    """
    persona = _persona(conn, id_cliente)
    juridico = es_juridico(persona)
    if not juridico:
        nacimiento = persona["FechaNacimiento"]
        if nacimiento is None:
            raise problema(
                422,
                "FECHA_NACIMIENTO_REQUERIDA",
                "Registre primero la fecha de nacimiento del cliente.",
            )
        if edad_en(nacimiento, hoy) >= _EDAD_CONSENTIMIENTO:
            if otorgante != "TITULAR":
                raise problema(
                    422,
                    "OTORGANTE_NO_VALIDO",
                    "Desde los 15 años autoriza el propio cliente.",
                )
            return None
    if otorgante != "REPRESENTANTE":
        raise problema(
            422,
            "OTORGANTE_NO_VALIDO",
            "Por una empresa autoriza su representante legal; por un menor de 15 años, "
            "su tutor.",
        )
    vinculo = relacion_vigente(
        conn, id_cliente, "RepresentanteLegal" if juridico else "Tutor", hoy
    )
    if vinculo is not None:
        return int(vinculo["IdClienteRelacionado"])
    if juridico and regla_empresarial_vigente(conn, id_cliente, hoy) is not None:
        return None
    raise problema(
        422,
        "REPRESENTANTE_NO_REGISTRADO",
        "El cliente no tiene un representante vigente registrado.",
    )


def suscribir(
    conn: Connection,
    id_cliente: int,
    *,
    tipo: TipoEnvio,
    accion: Accion,
    medio: Medio,
    referencia: str | None,
    por: int,
    version_texto: str | None = None,
    otorgante: Otorgante | None = None,
) -> None:
    _bloquear(conn, id_cliente)
    actual = datos.ultima_accion(conn, id_cliente, tipo)
    if actual not in _PASOS[tipo].get(accion, ()):
        raise problema(
            409,
            "SUSCRIPCION_NO_ADMITIDA",
            "Esa acción no corresponde al estado actual. Actualice la página.",
        )
    # Con el cliente ya bloqueado: dos altas a la vez no pasan del máximo
    if accion == "ALTA" and datos.altas_recientes(conn, id_cliente, tipo) >= MAX_ALTAS:
        raise problema(
            409,
            "DEMASIADAS_ALTAS",
            f"El cliente ya tuvo {MAX_ALTAS} altas de este tipo en las últimas 24 horas. "
            "Intente más tarde.",
        )
    id_representante = None
    if tipo == "COMERCIAL" and accion in ("ALTA", "CONFIRMACION"):
        if not referencia:
            raise problema(
                422,
                "REFERENCIA_REQUERIDA",
                "Indique el documento o registro donde consta la autorización.",
            )
        if accion == "CONFIRMACION":
            # Confirma el mismo texto que ya autorizó
            version_texto = datos.version_aceptada(conn, id_cliente, tipo)
        if not version_texto:
            raise problema(
                422,
                "VERSION_TEXTO_REQUERIDA",
                "Indique la versión del texto que aceptó el cliente.",
            )
        if otorgante is None:
            raise problema(422, "OTORGANTE_REQUERIDO", "Indique quién autoriza.")
        hoy = (repository.ahora(conn) - DESFASE).date()
        id_representante = _representante(conn, id_cliente, otorgante, hoy)
    datos.registrar(
        conn,
        id_cliente,
        tipo=tipo,
        accion=accion,
        medio=medio,
        referencia=referencia,
        version_texto=version_texto,
        otorgante=otorgante,
        id_representante=id_representante,
        por=por,
    )


def simular(
    conn: Connection, id_cliente: int, evento: str, monto: Decimal | None
) -> dict[str, Any]:
    """Qué pasaría ahora con un aviso así. No guarda ni envía nada."""
    conocido = EVENTOS.get(evento)
    if conocido is None:
        raise problema(422, "EVENTO_NO_VALIDO", "El evento no existe.")
    _persona(conn, id_cliente)
    filtro = para_envio(
        conn,
        evento=evento,
        categoria=conocido.categoria,
        id_cliente=id_cliente,
        monto=monto,
        ahora=repository.ahora(conn),
    )
    return {
        "se_envia": filtro.motivo is None,
        "obligatorio": conocido.categoria in OBLIGATORIAS,
        "motivo": filtro.motivo,
        "canales": [] if filtro.motivo else [c for c in CANALES if c in filtro.canales],
        "proximo_utc": filtro.proximo,
    }
