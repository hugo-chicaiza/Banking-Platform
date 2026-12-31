"""GOB-I01 · Comités, comisiones y cargos de control, con sus integrantes.

Tablas propias en CooperativaDB; la entidad la fijan la sesión y el aislamiento. Sin
DELETE: cese o anulación. Cada cambio bloquea los órganos y los comités de la entidad
antes de leer (K-DES-07) y deja su evento en la misma transacción, con ids y fechas
(K-REG-04). El personal está en SeguridadDB: se consulta antes de abrir la transacción.
La cédula solo sirve para saber si un cliente y un usuario son la misma persona y nunca
sale de aquí (K-DAT-06). Las reglas, en comites_reglas.
"""

import logging
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field
from sqlalchemy import (
    Connection,
    Date,
    column,
    func,
    insert,
    or_,
    select,
    table,
    update,
)
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.api.trazas import trazar
from app.core.database.db import get_engine
from app.core.security.auth import require_auth
from app.core.security.operador import auditar, exigir_id_interno
from app.modules.organizacion import comites_reglas as reglas
from app.modules.organizacion import gobierno, organigrama, repository, segmento
from app.modules.parametros.service import hoy

logger = logging.getLogger(__name__)

_T_COMITE = "Organizacion.ComiteGobierno"
_T_INTEGRANTE = "Organizacion.IntegranteComite"

_COMITE = table(
    "ComiteGobierno",
    column("IdEntidad"),
    column("IdComite"),
    column("Tipo"),
    column("Nombre"),
    column("AniosPeriodo"),
    column("Estado"),
    column("Version"),
    column("RegistradoPor"),
    schema="Organizacion",
)
_INCOMPATIBLE = table(
    "ComiteIncompatible",
    column("IdEntidad"),
    column("IdComite"),
    column("Cargo"),
    schema="Organizacion",
)
_INTEGRANTE = table(
    "IntegranteComite",
    column("IdEntidad"),
    column("IdIntegrante"),
    column("IdComite"),
    column("IdCliente"),
    column("IdUsuario"),
    column("Funcion"),
    column("Calidad"),
    column("IdTitular"),
    column("Puesto"),
    column("Desde", Date),
    column("Hasta", Date),
    column("FechaCese", Date),
    column("MotivoCese"),
    column("ReferenciaResolucion"),
    column("FechaAnulacionUTC"),
    column("MotivoAnulacion"),
    column("AnuladoPor"),
    column("Version"),
    column("RegistradoPor"),
    column("IdIntegranteCierre"),
    schema="Organizacion",
)
_CLIENTE = table(
    "Cliente",
    column("IdEntidad"),
    column("IdCliente"),
    column("Identificacion"),
    schema="Clientes",
)
# SeguridadDB
_USUARIO = table(
    "Usuarios",
    column("IdEntidad"),
    column("UsuarioID"),
    column("Nombres"),
    column("Apellidos"),
    column("Cedula"),
    column("BajaPersonalUTC"),
    column("RolesWorkOS"),
    column("KeyUsuario"),
    schema="Organizacion",
)

TipoComite = Literal[
    "Educacion",
    "Especial",
    "ResolucionConflictos",
    "BuenGobierno",
    "Elecciones",
    "Cumplimiento",
    "Riesgos",
    "Control",
]
Funcion = Literal[
    "Vocal",
    "Socio",
    "Legal",
    "VocalAdministracion",
    "VocalVigilancia",
    "Gerente",
    "RepresentanteLegal",
    "OficialCumplimiento",
    "Operaciones",
    "Tecnica",
    "Comercial",
    "Riesgos",
    "AuditorInterno",
    "Secretaria",
    "ResponsableLavado",
    "ResponsableUnidadRiesgos",
    "AdministradorRiesgos",
]
CalidadIntegrante = Literal["Titular", "Suplente", "Delegado"]
Puesto = Literal["Presidente", "Secretario"]
CargoIncompatible = Literal["Vocal", "Gerente", "Representante", "Empleado"]


class ComiteAlta(gobierno._Entrada):
    tipo: TipoComite
    nombre: gobierno.Nombre
    anios_periodo: Annotated[int, Field(ge=1, le=4)] | None = None
    incompatibles: list[CargoIncompatible] = Field(default_factory=list, max_length=4)


class ComiteGobierno(CamelModel):
    id_comite: int
    tipo: TipoComite
    nombre: str
    anios_periodo: int | None
    incompatibles: list[CargoIncompatible]
    version: int


class IntegranteAlta(gobierno._Entrada):
    id_cliente: gobierno.Identificador | None = None
    id_usuario: gobierno.Identificador | None = None
    funcion: Funcion
    calidad: CalidadIntegrante
    id_titular: gobierno.Identificador | None = None
    puesto: Puesto | None = None
    desde: date
    hasta: date | None = None
    referencia_resolucion: gobierno.Referencia
    declaracion: gobierno.DeclaracionAlta | None = None


class IntegranteCese(gobierno._Entrada):
    fecha_cese: date
    motivo: gobierno.Motivo
    version: gobierno.Version


class IntegranteAnulacion(gobierno._Entrada):
    motivo: gobierno.Motivo
    version: gobierno.Version


class IntegranteComite(CamelModel):
    id_integrante: int
    id_comite: int
    nombre: str | None
    es_personal: bool
    funcion: Funcion
    calidad: CalidadIntegrante
    id_titular: int | None
    puesto: Puesto | None
    con_voto: bool
    desde: date
    hasta: date | None
    fecha_cese: date | None
    estado: Literal["Vigente", "PeriodoVencido", "SinCargo"]
    version: int
    # Solo en la consulta; None: no se le exige
    expediente_completo: bool | None = None


class AvisoComite(CamelModel):
    codigo: str
    id_comite: int | None
    id_integrante: int | None
    parametros: dict[str, int | date | str]


class Comites(CamelModel):
    fecha: date
    comites: list[ComiteGobierno]
    integrantes: list[IntegranteComite]
    avisos: list[AvisoComite]


class IntegranteConAvisos(CamelModel):
    integrante: IntegranteComite
    avisos: list[AvisoComite]


class IntegranteAnulado(CamelModel):
    id_integrante: int


class PersonaDelPersonal(CamelModel):
    id_usuario: int
    nombre: str


router = APIRouter(
    prefix="/organizacion/gobierno",
    tags=["organizacion"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_auth),
        trazar("ORG_COMITES", _T_INTEGRANTE, auditar=True),
    ],
)


# --- Errores ---------------------------------------------------------------------------


@contextmanager
def _rechazos() -> Iterator[None]:
    """Va dentro de `_operacion`, antes de su traducción de choques."""
    try:
        yield
    except reglas.Rechazo as r:
        raise problema(r.status, r.code, r.mensaje) from None
    except DBAPIError as error:
        if "UX_ComiteGobierno_Activo" in str(error.orig):
            raise problema(
                409, "COMITE_DUPLICADO", "Ya existe un comité activo de ese tipo."
            ) from None
        raise


# --- Personal (SeguridadDB) y personas -------------------------------------------------


@contextmanager
def _directorio() -> Iterator[Connection]:
    with get_engine("seguridad").connect() as conn:
        yield conn


def _sin_directorio(error: SQLAlchemyError) -> None:
    logger.warning("directorio de personal no disponible tipo=%s", type(error).__name__)


def _no_disponible() -> HTTPException:
    return problema(
        503,
        "DIRECTORIO_NO_DISPONIBLE",
        "No se pudo comprobar el personal; intente de nuevo.",
    )


def _base(identificacion: str | None) -> str | None:
    """La cédula de un documento; el RUC de una persona natural es cédula + 001."""
    texto = (identificacion or "").strip()
    if len(texto) == 13 and texto.endswith("001"):
        texto = texto[:10]
    return texto or None


@dataclass(frozen=True)
class _Identidad:
    """Quién es la misma persona que un `cliente:ID` o un `usuario:ID`."""

    clientes: frozenset[int]
    usuarios: frozenset[int]
    # Usuarios suyos sin baja del personal: con alguno, es personal
    sin_baja: frozenset[int]
    roles: frozenset[str]


def _identidades(
    conn: Connection, clientes: set[int], usuarios: set[int]
) -> tuple[dict[str, _Identidad], bool]:
    """(identidad por clave, si respondió SeguridadDB). Se enlazan por cédula; sin
    cédula, cada quien es solo quien es: nunca se compara un vacío con otro."""
    de_cliente = {
        f["IdCliente"]: _base(f["Identificacion"])
        for lote in gobierno._en_lotes(clientes)
        for f in conn.execute(
            select(_CLIENTE.c.IdCliente, _CLIENTE.c.Identificacion).where(
                gobierno._de_la_entidad(_CLIENTE), _CLIENTE.c.IdCliente.in_(lote)
            )
        ).mappings()
    }
    filas: list[Any] = []
    disponible = True
    try:
        with _directorio() as directorio:
            persona = or_(
                _USUARIO.c.KeyUsuario.is_(None), _USUARIO.c.KeyUsuario != "sys"
            )
            consulta = select(
                _USUARIO.c.UsuarioID,
                _USUARIO.c.Cedula,
                _USUARIO.c.BajaPersonalUTC,
                _USUARIO.c.RolesWorkOS,
            ).where(gobierno._de_la_entidad(_USUARIO), persona)
            for lote in gobierno._en_lotes(usuarios):
                propios = consulta.where(_USUARIO.c.UsuarioID.in_(lote))
                filas += directorio.execute(propios).mappings().all()
            cedulas = {b for b in de_cliente.values() if b} | {
                b for f in filas if (b := _base(f["Cedula"]))
            }
            for lote in gobierno._en_lotes(cedulas):
                suyas = consulta.where(_USUARIO.c.Cedula.in_(lote))
                filas += directorio.execute(suyas).mappings().all()
    except SQLAlchemyError as error:
        _sin_directorio(error)
        disponible = False
    por_usuario = {f["UsuarioID"]: f for f in filas}
    bases = {b for b in de_cliente.values() if b} | {
        b for f in por_usuario.values() if (b := _base(f["Cedula"]))
    }
    documentos = bases | {f"{b}001" for b in bases}
    clientes_de: dict[str, set[int]] = {}
    for lote in gobierno._en_lotes(documentos):
        for f in conn.execute(
            select(_CLIENTE.c.IdCliente, _CLIENTE.c.Identificacion).where(
                gobierno._de_la_entidad(_CLIENTE), _CLIENTE.c.Identificacion.in_(lote)
            )
        ).mappings():
            if base := _base(f["Identificacion"]):
                clientes_de.setdefault(base, set()).add(f["IdCliente"])

    def identidad(
        base: str | None, cliente: int | None, usuario: int | None
    ) -> _Identidad:
        suyos = {
            id_
            for id_, f in por_usuario.items()
            if id_ == usuario or (base is not None and _base(f["Cedula"]) == base)
        }
        sin_baja = {
            i
            for i in suyos
            if i in por_usuario and por_usuario[i]["BajaPersonalUTC"] is None
        }
        return _Identidad(
            clientes=frozenset(
                clientes_de.get(base or "", set()) | ({cliente} if cliente else set())
            ),
            usuarios=frozenset(suyos | ({usuario} if usuario else set())),
            sin_baja=frozenset(sin_baja),
            roles=frozenset(
                rol.strip()
                for i in sin_baja
                for rol in (por_usuario[i]["RolesWorkOS"] or "").split(",")
                if rol.strip()
            ),
        )

    salida = {f"cliente:{c}": identidad(de_cliente.get(c), c, None) for c in clientes}
    for u in usuarios:
        fila = por_usuario.get(u)
        salida[f"usuario:{u}"] = identidad(
            _base(fila["Cedula"]) if fila else None, None, u
        )
    return salida, disponible


@dataclass(frozen=True)
class _Conocidos:
    """De quien entra y del personal que ya integra algún comité."""

    nuevo: _Identidad
    identidades: dict[str, _Identidad]


def _identificar(
    conn: Connection,
    id_cliente: int | None,
    id_usuario: int | None,
    mas: Callable[[Connection, set[int]], set[int]] | None = None,
) -> _Conocidos:
    # `mas`: otros clientes que hay que conocer, para no leer la identidad dos veces
    """Antes de escribir: si SeguridadDB no responde, no se registra."""
    if (id_cliente is None) == (id_usuario is None):
        raise problema(
            422, "DATOS_INCOHERENTES", "Indique un cliente o una persona del personal."
        )
    with conn.begin():
        if id_cliente is not None:
            gobierno._exigir_cliente(conn, id_cliente)
        integrantes = [i for i, _ in _integrantes(conn).values()]
        clientes = _ids(integrantes, "cliente") | {id_cliente} - {None}
        usuarios = _ids(integrantes, "usuario") | {id_usuario} - {None}
        if mas is not None:
            clientes = mas(conn, clientes)  # type: ignore[arg-type]
        identidades, disponible = _identidades(conn, clientes, usuarios)  # type: ignore[arg-type]
    if not disponible:
        raise _no_disponible()
    if id_cliente is not None:
        return _Conocidos(identidades[f"cliente:{id_cliente}"], identidades)
    nuevo = identidades[f"usuario:{id_usuario}"]
    if id_usuario not in nuevo.sin_baja:
        raise problema(
            422,
            "USUARIO_NO_DISPONIBLE",
            "La persona no está disponible en el personal.",
        )
    return _Conocidos(nuevo, identidades)


def _claves_de(identidad: _Identidad) -> frozenset[str]:
    return frozenset(
        [f"cliente:{c}" for c in identidad.clientes]
        + [f"usuario:{u}" for u in identidad.usuarios]
    )


def _claves(identidades: dict[str, _Identidad]) -> dict[str, frozenset[str]]:
    return {k: _claves_de(v) for k, v in identidades.items()}


def _para_reabrir(conn: Connection, id_integrante: int) -> dict[str, _Identidad]:
    """Solo si anular reabre alguna fila hace falta saber quién es quién."""
    with conn.begin():
        integrantes = [i for i, _ in _integrantes(conn).values()]
        if not any(i.id_cierre == id_integrante for i in integrantes):
            return {}
        identidades, disponible = _identidades(
            conn, _ids(integrantes, "cliente"), _ids(integrantes, "usuario")
        )
    if not disponible:
        raise _no_disponible()
    return identidades


def _previo[T](consulta: Callable[[], T]) -> tuple[T | None, HTTPException | None]:
    """Lo que se lee antes de la transacción: su rechazo se lanza dentro de la
    operación, para que también quede auditado."""
    try:
        return consulta(), None
    except HTTPException as error:
        return None, error


# --- Lecturas --------------------------------------------------------------------------


def _comites(conn: Connection, *, bloquear: bool = False) -> dict[int, Any]:
    """Los activos, con su fila: {id: (regla, fila)}."""
    consulta = select(_COMITE)
    if bloquear:
        consulta = consulta.with_hint(_COMITE, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
    filas = (
        conn.execute(
            consulta.where(
                gobierno._de_la_entidad(_COMITE), _COMITE.c.Estado == "A"
            ).order_by(_COMITE.c.IdComite)
        )
        .mappings()
        .all()
    )
    incompatibles: dict[int, set[str]] = {}
    for f in conn.execute(
        select(_INCOMPATIBLE).where(gobierno._de_la_entidad(_INCOMPATIBLE))
    ).mappings():
        incompatibles.setdefault(f["IdComite"], set()).add(f["Cargo"])
    return {
        f["IdComite"]: (
            reglas.Comite(
                f["IdComite"],
                f["Tipo"],
                f["AniosPeriodo"],
                frozenset(incompatibles.get(f["IdComite"], ())),
            ),
            f,
        )
        for f in filas
    }


def _integrantes(conn: Connection) -> dict[int, tuple[reglas.Integrante, int]]:
    """Cada integrante con su versión. Lo anulado no cuenta para nada."""
    filas = conn.execute(
        select(_INTEGRANTE)
        .where(
            gobierno._de_la_entidad(_INTEGRANTE),
            _INTEGRANTE.c.FechaAnulacionUTC.is_(None),
        )
        .order_by(_INTEGRANTE.c.IdIntegrante)
    ).mappings()
    return {
        f["IdIntegrante"]: (
            reglas.Integrante(
                id=f["IdIntegrante"],
                id_comite=f["IdComite"],
                persona=(
                    f"cliente:{f['IdCliente']}"
                    if f["IdCliente"] is not None
                    else f"usuario:{f['IdUsuario']}"
                ),
                funcion=f["Funcion"],
                calidad=f["Calidad"],
                desde=f["Desde"],
                hasta=f["Hasta"],
                cese=f["FechaCese"],
                id_titular=f["IdTitular"],
                puesto=f["Puesto"],
                id_cierre=f["IdIntegranteCierre"],
            ),
            f["Version"],
        )
        for f in filas.all()
    }


def _ids(integrantes: list[reglas.Integrante], clase: str) -> set[int]:
    return {
        int(i.persona.partition(":")[2])
        for i in integrantes
        if i.persona.startswith(f"{clase}:")
    }


def _segmento(conn: Connection, fecha: date) -> int | None:
    """El historial manda sobre la ficha."""
    vigente = segmento.vigente(conn, fecha)
    if vigente is not None:
        return vigente
    return (repository.obtener_entidad(conn) or {}).get("segmento")


@dataclass(frozen=True)
class _Foto:
    """Todo lo de CooperativaDB que necesita una respuesta, leído de una vez."""

    integrantes: dict[int, tuple[reglas.Integrante, int]]
    comites: dict[int, Any]
    organos: dict[int, Any]
    miembros: list[Any]
    nombres: dict[int, str]
    segmento: int | None

    def activos(self) -> list[reglas.Integrante]:
        return [i for i, _ in self.integrantes.values() if i.id_comite in self.comites]


def _foto(conn: Connection, fecha: date) -> _Foto:
    # Los integrantes antes que los comités: un alta a mitad no deja uno sin su comité
    integrantes = _integrantes(conn)
    return _Foto(
        integrantes,
        _comites(conn),
        gobierno._organos(gobierno._filas_organos(conn)),
        gobierno._solo(gobierno._miembros(conn)),
        gobierno._nombres(conn, _ids([i for i, _ in integrantes.values()], "cliente")),
        _segmento(conn, fecha),
    )


def _sin_cargo(
    integrantes: list[reglas.Integrante],
    identidades: dict[str, _Identidad],
    disponible: bool,
    organos: dict[int, Any],
    miembros: list[Any],
    fecha: date,
) -> frozenset[int]:
    """Quién ya no tiene el cargo que exige su función, y el delegado sin titular. Del
    personal sin directorio no se afirma nada."""
    salida = set()
    claves = _claves(identidades)
    # Sin directorio no se sabe si un usuario es el titular que salió
    hay_personal = not disponible and any(
        i.persona.startswith("usuario:") for i in integrantes
    )
    for i in integrantes:
        if not hay_personal and reglas.delegado_sin_titular(
            i, integrantes, fecha, claves
        ):
            salida.add(i.id)
        exigidos = reglas.CARGO_DE_FUNCION.get(i.funcion)
        identidad = identidades.get(i.persona)
        if not exigidos or identidad is None:
            continue
        if i.persona.startswith("usuario:") and not disponible:
            continue
        cargos = reglas.cargos_en(miembros, organos, identidad.clientes, fecha)
        if not exigidos & cargos:
            salida.add(i.id)
    return frozenset(salida)


def _persona(
    identidad: _Identidad,
    organos: dict[int, Any],
    miembros: list[Any],
    desde: date,
    hasta: date,
) -> reglas.Persona:
    return reglas.Persona(
        claves=_claves_de(identidad),
        es_cliente=bool(identidad.clientes),
        es_personal=bool(identidad.sin_baja),
        roles=identidad.roles,
        cargos=reglas.cargos_en(miembros, organos, identidad.clientes, desde),
        tenidos=reglas.cargos_durante(miembros, identidad.clientes, desde, hasta),
        fue_vocal=reglas.fue_vocal(miembros, identidad.clientes, desde, hasta),
    )


@dataclass(frozen=True)
class _Vista:
    """Lo que se muestra de unos integrantes en una fecha."""

    sin_cargo: frozenset[int]
    no_comprobados: frozenset[int]
    incompatibles: frozenset[int]
    nombres: dict[str, str]
    claves: dict[str, frozenset[str]]


def _vista(conn: Connection, foto: _Foto, fecha: date) -> _Vista:
    """Si SeguridadDB no responde, el personal va sin nombre y de él no se afirma que
    perdió el cargo."""
    integrantes = foto.activos()
    usuarios = _ids(integrantes, "usuario")
    identidades, disponible = _identidades(conn, _ids(integrantes, "cliente"), usuarios)
    incompatibles = set()
    for i in integrantes:
        if not i.ocupa(fecha):
            continue
        # Lo sobrevenido es de la fecha consultada; lo anterior se miró al registrar
        persona = _persona(
            identidades[i.persona], foto.organos, foto.miembros, fecha, fecha
        )
        comite = foto.comites[i.id_comite][0]
        if reglas.cargo_incompatible(comite, persona) or reglas.rol_incompatible(
            i.funcion, persona
        ):
            incompatibles.add(i.id)
    nombres = {f"cliente:{id_}": n for id_, n in foto.nombres.items()}
    if usuarios:
        try:
            with _directorio() as directorio:
                personal = organigrama.nombres_de(directorio, usuarios, set())
            nombres |= {f"usuario:{id_}": n for id_, n in personal.usuarios.items()}
        except SQLAlchemyError as error:
            _sin_directorio(error)
    return _Vista(
        _sin_cargo(
            integrantes, identidades, disponible, foto.organos, foto.miembros, fecha
        ),
        frozenset(
            i.id
            for i in integrantes
            if i.persona.startswith("cliente:") and not identidades[i.persona].usuarios
        ),
        frozenset(incompatibles),
        nombres,
        _claves(identidades),
    )


def _avisos_de(foto: _Foto, vista: _Vista, fecha: date) -> list[reglas.Aviso]:
    return reglas.avisos(
        [c for c, _ in foto.comites.values()],
        foto.activos(),
        vista.sin_cargo,
        vista.no_comprobados,
        foto.segmento,
        fecha,
        vista.incompatibles,
        vista.claves,
    )


# --- Respuestas ------------------------------------------------------------------------


def _comite_salida(comite: reglas.Comite, fila: Mapping[Any, Any]) -> ComiteGobierno:
    return ComiteGobierno(
        id_comite=comite.id,
        tipo=fila["Tipo"],
        nombre=fila["Nombre"],
        anios_periodo=comite.anios,
        incompatibles=sorted(comite.incompatibles),  # type: ignore[arg-type]
        version=fila["Version"],
    )


def _salida(
    i: reglas.Integrante, version: int, tipo: str, vista: _Vista, fecha: date
) -> IntegranteComite:
    return IntegranteComite(
        id_integrante=i.id,
        id_comite=i.id_comite,
        nombre=vista.nombres.get(i.persona),
        es_personal=i.persona.startswith("usuario:"),
        funcion=i.funcion,  # type: ignore[arg-type]
        calidad=i.calidad,  # type: ignore[arg-type]
        id_titular=i.id_titular,
        puesto=i.puesto,  # type: ignore[arg-type]
        con_voto=reglas.con_voto(tipo, i.funcion),
        desde=i.desde,
        hasta=i.hasta,
        fecha_cese=i.cese,
        estado=reglas.estado(i, i.id in vista.sin_cargo, fecha),  # type: ignore[arg-type]
        version=version,
    )


def _avisos_salida(avisos: list[reglas.Aviso]) -> list[AvisoComite]:
    return [
        AvisoComite(
            codigo=a.codigo,
            id_comite=a.id_comite,
            id_integrante=a.id_integrante,
            parametros=a.parametros,
        )
        for a in avisos
    ]


def _con_avisos(conn: Connection, foto: _Foto, id_: int) -> IntegranteConAvisos:
    """El integrante recién cambiado y lo que queda pendiente en su comité hoy. La foto
    es de la transacción: un cambio posterior de otro no altera la respuesta."""
    corte = hoy()
    i, version = foto.integrantes[id_]
    vista = _vista(conn, foto, corte)
    return IntegranteConAvisos(
        integrante=_salida(i, version, foto.comites[i.id_comite][0].tipo, vista, corte),
        avisos=_avisos_salida(
            [a for a in _avisos_de(foto, vista, corte) if a.id_comite == i.id_comite]
        ),
    )


def _auditable(i: reglas.Integrante) -> dict[str, Any]:
    clase, _, id_ = i.persona.partition(":")
    return {
        "idIntegrante": i.id,
        "idComite": i.id_comite,
        "idCliente": int(id_) if clase == "cliente" else None,
        "idUsuario": int(id_) if clase == "usuario" else None,
        "funcion": i.funcion,
        "calidad": i.calidad,
        "idTitular": i.id_titular,
        "puesto": i.puesto,
        "desde": gobierno._json(i.desde),
        "hasta": gobierno._json(i.hasta),
        "fechaCese": gobierno._json(i.cese),
    }


# --- Cambios ---------------------------------------------------------------------------


def _actualizar(conn: Connection, id_: int, **valores: Any) -> None:
    conn.execute(
        update(_INTEGRANTE)
        .where(gobierno._de_la_entidad(_INTEGRANTE), _INTEGRANTE.c.IdIntegrante == id_)
        .values(**valores, Version=_INTEGRANTE.c.Version + 1)
    )


def _bloquear(conn: Connection) -> tuple[dict[int, Any], dict[int, Any]]:
    """(órganos, comités). Primero los órganos: un cese de gobierno no puede colarse
    entre la comprobación del cargo y el alta."""
    organos = gobierno._bloquear(conn)
    return organos, _comites(conn, bloquear=True)


def _por_cambiar(
    integrantes: Mapping[int, tuple[reglas.Integrante, int]], id_: int, version: int
) -> reglas.Integrante:
    if id_ not in integrantes:
        raise problema(404, "INTEGRANTE_NO_ENCONTRADO", "El integrante no existe.")
    integrante, actual = integrantes[id_]
    if actual != version:
        raise gobierno._cambiado()
    return integrante


# --- Rutas -----------------------------------------------------------------------------


@router.get("/comites", response_model=Comites)
def consultar_comites(
    conn: gobierno.Db,
    _usuario: gobierno.Consulta,
    fecha: Annotated[date | None, Query()] = None,
) -> Comites:
    """Comités, sus integrantes en esa fecha y avisos."""
    corte = fecha or hoy()
    foto = _foto(conn, corte)
    vista = _vista(conn, foto, corte)
    visibles = [i for i in foto.activos() if i.ocupa(corte)]
    completos: dict[int, bool] = {}
    del_expediente: list[tuple[str, int]] = []
    # De un día pasado no se afirma nada del expediente: se mira con lo de hoy
    if corte >= hoy():
        completos, del_expediente = gobierno._expediente().resumen_comites(
            conn, [i.id for i in visibles if i.cese is None]
        )
    comite_de = {i.id: i.id_comite for i in visibles}
    return Comites(
        fecha=corte,
        comites=[_comite_salida(c, f) for c, f in foto.comites.values()],
        integrantes=[
            _salida(
                i,
                foto.integrantes[i.id][1],
                foto.comites[i.id_comite][0].tipo,
                vista,
                corte,
            ).model_copy(update={"expediente_completo": completos.get(i.id)})
            for i in visibles
        ],
        avisos=_avisos_salida(
            _avisos_de(foto, vista, corte)
            + [
                reglas.Aviso(codigo, comite_de[id_], id_, {})
                for codigo, id_ in del_expediente
            ]
        ),
    )


@router.post("/comites", status_code=201, response_model=ComiteGobierno)
def crear_comite(
    datos: ComiteAlta,
    request: Request,
    usuario: gobierno.Administra,
    conn: gobierno.Db,
) -> ComiteGobierno:
    with (
        gobierno._operacion(
            "ORG_COMITE_CREADO", _T_COMITE, usuario, request, conn
        ) as registro,
        _rechazos(),
    ):
        anios = reglas.anios_del_comite(datos.tipo, datos.anios_periodo)
        id_ = conn.execute(
            insert(_COMITE)
            .values(
                Tipo=datos.tipo,
                Nombre=datos.nombre,
                AniosPeriodo=anios,
                RegistradoPor=exigir_id_interno(usuario.interno()),
            )
            .returning(_COMITE.c.IdComite)
        ).scalar_one()
        incompatibles = sorted(set(datos.incompatibles))
        for cargo in incompatibles:
            conn.execute(insert(_INCOMPATIBLE).values(IdComite=id_, Cargo=cargo))
        creado = _comite_salida(*_comites(conn)[id_])
        gobierno._confirmar(
            registro,
            conn,
            id_,
            {
                "idComite": id_,
                "tipo": datos.tipo,
                "aniosPeriodo": anios,
                "incompatibles": incompatibles,
            },
        )
        return creado


@router.post(
    "/comites/{id_comite}/integrantes",
    status_code=201,
    response_model=IntegranteConAvisos,
)
def registrar_integrante(
    id_comite: gobierno.Id,
    datos: IntegranteAlta,
    request: Request,
    usuario: gobierno.Administra,
    conn: gobierno.Db,
) -> IntegranteConAvisos:
    conocidos, fallo = _previo(
        lambda: _identificar(
            conn,
            datos.id_cliente,
            datos.id_usuario,
            gobierno._expediente().clientes_a_conocer,
        )
    )
    previo = gobierno._expediente().ya_identificados(conocidos, fallo)
    with (
        gobierno._operacion(
            "ORG_COMITE_INTEGRANTE_CREADO", _T_INTEGRANTE, usuario, request, conn
        ) as registro,
        _rechazos(),
    ):
        if fallo is not None:
            raise fallo
        assert conocidos is not None  # nosec B101 - sin fallo hay identidad
        organos, comites = _bloquear(conn)
        if id_comite not in comites:
            raise problema(404, "COMITE_NO_ENCONTRADO", "El comité no existe.")
        comite = comites[id_comite][0]
        corte = hoy()
        reglas.exigir_fechas(datos.calidad, datos.desde, datos.hasta, corte)
        reglas.exigir_funcion(comite, datos.funcion, datos.calidad)
        nuevo = reglas.Integrante(
            id=0,
            id_comite=id_comite,
            persona=(
                f"cliente:{datos.id_cliente}"
                if datos.id_cliente is not None
                else f"usuario:{datos.id_usuario}"
            ),
            funcion=datos.funcion,
            calidad=datos.calidad,
            desde=datos.desde,
            id_titular=datos.id_titular,
            puesto=datos.puesto,
        )
        nuevo = replace(
            nuevo,
            hasta=reglas.fin_de_periodo(
                comite, datos.funcion, datos.calidad, datos.desde, datos.hasta
            ),
        )
        integrantes = [i for i, _ in _integrantes(conn).values()]
        miembros = gobierno._solo(gobierno._miembros(conn))
        persona = _persona(conocidos.nuevo, organos, miembros, nuevo.desde, corte)
        renovados = reglas.por_renovar(nuevo, persona, integrantes)
        integrantes = [
            replace(i, cese=nuevo.desde) if i in renovados else i for i in integrantes
        ]
        sin_cargo = _sin_cargo(
            integrantes, conocidos.identidades, True, organos, miembros, corte
        )
        pendientes = frozenset(
            i.id
            for i in integrantes
            if i.cese is None and (i.id in sin_cargo or i.vencido(corte))
        )
        titular = next((i for i in integrantes if i.id == nuevo.id_titular), None)
        reglas.exigir_titular(nuevo, titular)
        reglas.exigir_condiciones(comite, nuevo, persona)
        reglas.exigir_una_vez(nuevo, persona, integrantes)
        reglas.exigir_secretaria(
            {id_: c for id_, (c, _) in comites.items()}, nuevo, persona, integrantes
        )
        reglas.exigir_cupo(
            comite, nuevo, integrantes, pendientes, _claves(conocidos.identidades)
        )
        reglas.exigir_puesto(comite, nuevo, integrantes, pendientes)
        reglas.exigir_reeleccion(comite, nuevo, persona, integrantes, corte)
        pendientes_de_expediente = gobierno._expediente().exigir_alta_integrante(
            conn,
            previo,
            nuevo,
            comite.tipo,
            datos.declaracion,
            [i.id for i in renovados],
        )
        id_ = conn.execute(
            insert(_INTEGRANTE)
            .values(
                IdComite=id_comite,
                IdCliente=datos.id_cliente,
                IdUsuario=datos.id_usuario,
                Funcion=nuevo.funcion,
                Calidad=nuevo.calidad,
                IdTitular=nuevo.id_titular,
                Puesto=nuevo.puesto,
                Desde=nuevo.desde,
                Hasta=nuevo.hasta,
                ReferenciaResolucion=datos.referencia_resolucion,
                RegistradoPor=exigir_id_interno(usuario.interno()),
            )
            .returning(_INTEGRANTE.c.IdIntegrante)
        ).scalar_one()
        id_declaracion = None
        if datos.declaracion is not None:
            id_declaracion = gobierno._expediente().guardar_declaracion(
                conn, "integrantes", id_, datos.declaracion, "Alta", usuario
            )
        for i in renovados:
            _actualizar(
                conn,
                i.id,
                FechaCese=nuevo.desde,
                MotivoCese="Renovación del período",
                IdIntegranteCierre=id_,
            )
            # La fila que se cierra sola deja su propio evento de salida
            with auditar(
                "ORG_COMITE_INTEGRANTE_CESADO",
                _T_INTEGRANTE,
                usuario,
                ip_cliente(request.scope),
                "GOB-I01",
                str(i.id),
            ) as salida:
                gobierno._confirmar(
                    salida,
                    conn,
                    i.id,
                    _auditable(replace(i, cese=nuevo.desde)),
                    _auditable(i),
                )
        foto = _foto(conn, corte)
        gobierno._confirmar(
            registro,
            conn,
            id_,
            _auditable(replace(nuevo, id=id_))
            | {
                "periodosCerrados": [i.id for i in renovados],
                "idDeclaracion": id_declaracion,
            },
        )
    # Fuera de la transacción: la respuesta consulta otra vez SeguridadDB
    salida = _con_avisos(conn, foto, id_)
    salida.avisos += _avisos_salida(
        [reglas.Aviso(c, id_comite, id_, {}) for c in pendientes_de_expediente]
    )
    return salida


@router.post("/integrantes/{id_integrante}/cese", response_model=IntegranteConAvisos)
def cesar_integrante(
    id_integrante: gobierno.Id,
    datos: IntegranteCese,
    request: Request,
    usuario: gobierno.Administra,
    conn: gobierno.Db,
) -> IntegranteConAvisos:
    with (
        gobierno._operacion(
            "ORG_COMITE_INTEGRANTE_CESADO",
            _T_INTEGRANTE,
            usuario,
            request,
            conn,
            str(id_integrante),
        ) as registro,
        _rechazos(),
    ):
        _bloquear(conn)
        antes = _por_cambiar(_integrantes(conn), id_integrante, datos.version)
        if antes.cese is not None:
            raise gobierno._cambiado()
        gobierno._exigir_pasada(datos.fecha_cese)
        if datos.fecha_cese < antes.desde:
            raise gobierno._fechas("La salida es anterior al inicio.")
        _actualizar(
            conn, id_integrante, FechaCese=datos.fecha_cese, MotivoCese=datos.motivo
        )
        foto = _foto(conn, hoy())
        gobierno._confirmar(
            registro,
            conn,
            id_integrante,
            _auditable(replace(antes, cese=datos.fecha_cese)),
            _auditable(antes),
        )
    return _con_avisos(conn, foto, id_integrante)


@router.post("/integrantes/{id_integrante}/anulacion", response_model=IntegranteAnulado)
def anular_integrante(
    id_integrante: gobierno.Id,
    datos: IntegranteAnulacion,
    request: Request,
    usuario: gobierno.Administra,
    conn: gobierno.Db,
) -> IntegranteAnulado:
    """Un registro hecho por error deja de contar; si era una renovación, vuelve a
    quedar abierta la fila que cerró."""
    identidades, fallo = _previo(lambda: _para_reabrir(conn, id_integrante))
    with (
        gobierno._operacion(
            "ORG_COMITE_INTEGRANTE_ANULADO",
            _T_INTEGRANTE,
            usuario,
            request,
            conn,
            str(id_integrante),
        ) as registro,
        _rechazos(),
    ):
        if fallo is not None:
            raise fallo
        _, comites = _bloquear(conn)
        integrantes = _integrantes(conn)
        antes = _por_cambiar(integrantes, id_integrante, datos.version)
        if any(i.id_titular == id_integrante for i, _ in integrantes.values()):
            raise gobierno._no_anulable(
                "Anule antes sus suplentes o delegados registrados."
            )
        reabiertos = [
            replace(i, cese=None, id_cierre=None)
            for i, _ in integrantes.values()
            if i.id_cierre == id_integrante
        ]
        ids = {i.id for i in reabiertos} | {id_integrante}
        restantes = [i for i, _ in integrantes.values() if i.id not in ids] + reabiertos
        for i in reabiertos:
            reglas.exigir_reapertura(
                {id_: c for id_, (c, _) in comites.items()},
                i,
                restantes,
                _claves(identidades or {}),
            )
            _actualizar(
                conn, i.id, FechaCese=None, MotivoCese=None, IdIntegranteCierre=None
            )
        _actualizar(
            conn,
            id_integrante,
            FechaAnulacionUTC=func.sysutcdatetime(),
            MotivoAnulacion=datos.motivo,
            AnuladoPor=exigir_id_interno(usuario.interno()),
        )
        gobierno._confirmar(
            registro,
            conn,
            id_integrante,
            {
                "idIntegrante": id_integrante,
                "anulado": True,
                "periodosReabiertos": [i.id for i in reabiertos],
            },
            _auditable(antes),
        )
        return IntegranteAnulado(id_integrante=id_integrante)


@router.get("/personal", response_model=list[PersonaDelPersonal])
def buscar_personal(
    _usuario: gobierno.Administra,
    q: Annotated[str, Query(min_length=2, max_length=100)],
) -> list[PersonaDelPersonal]:
    """Hasta 20 personas del personal por nombre; sin cédula ni correo."""
    patron = q.strip()
    if len(patron) < 2:
        raise problema(422, "BUSQUEDA_CORTA", "Escriba al menos dos letras.")
    try:
        with _directorio() as directorio:
            filas = organigrama.buscar_personas(
                directorio, patron, 20, column("BajaPersonalUTC").is_(None)
            )
    except SQLAlchemyError as error:
        _sin_directorio(error)
        raise _no_disponible() from None
    return [PersonaDelPersonal(id_usuario=f["id"], nombre=f["nombre"]) for f in filas]
