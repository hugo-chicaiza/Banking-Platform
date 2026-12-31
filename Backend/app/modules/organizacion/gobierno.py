"""GOB-I01 · Órganos de gobierno, sus miembros por períodos y sus dignidades.

CooperativaDB. La entidad la fijan la sesión y el aislamiento (IdEntidad por DEFAULT).
Sin DELETE: se cierra con un cese o, si fue un error, se anula y deja de contar. Cada cambio bloquea los órganos de la entidad antes de
leer períodos (K-DES-07) y deja su evento en la misma transacción, con ids, cargo y
fechas: ni nombres ni el detalle del cese (K-REG-04). Las reglas, en gobierno_reglas.
"""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import ConfigDict, Field, StringConstraints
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
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import CamelModel
from app.core.api.trazas import trazar
from app.core.database.db import cooperativa
from app.core.database.entidad import id_actual
from app.core.security.auth import Usuario, require_auth, require_roles
from app.core.security.operador import auditar, exigir_id_interno
from app.modules.organizacion import gobierno_reglas as reglas
from app.modules.organizacion import socios
from app.modules.parametros.service import hoy

_T_ORGANO = "Organizacion.OrganoGobierno"
_T_MIEMBRO = "Organizacion.MiembroGobierno"
_T_DIGNIDAD = "Organizacion.DignidadGobierno"

_ORGANO = table(
    "OrganoGobierno",
    column("IdEntidad"),
    column("IdOrgano"),
    column("Tipo"),
    column("Nombre"),
    column("Atribuciones"),
    column("ModalidadAsamblea"),
    column("PrincipalesEstatuto"),
    column("AniosPeriodo"),
    column("AntiguedadMinimaAnios"),
    column("Estado"),
    column("Version"),
    column("RegistradoPor"),
    schema="Organizacion",
)
_MIEMBRO = table(
    "MiembroGobierno",
    column("IdEntidad"),
    column("IdMiembro"),
    column("IdOrgano"),
    column("IdCliente"),
    column("Cargo"),
    column("Calidad"),
    column("IdPrincipal"),
    column("FechaEleccion", Date),
    column("FechaRegistro", Date),
    column("VigenteDesde", Date),
    column("FechaFin", Date),
    column("FechaCese", Date),
    column("CausaCese"),
    column("DetalleCese"),
    column("IdMiembroOrigen"),
    column("CompletaPeriodo"),
    column("EsHistorico"),
    column("ReferenciaActa"),
    column("IdMiembroCierre"),
    column("FechaAnulacionUTC"),
    column("MotivoAnulacion"),
    column("AnuladoPor"),
    column("Version"),
    column("RegistradoPor"),
    schema="Organizacion",
)
_DIGNIDAD = table(
    "DignidadGobierno",
    column("IdEntidad"),
    column("IdDignidad"),
    column("IdOrgano"),
    column("IdCliente"),
    column("IdMiembro"),
    column("Dignidad"),
    column("Desde", Date),
    column("Hasta", Date),
    column("ReferenciaResolucion"),
    column("FechaCapacitacion", Date),
    column("FechaAnulacionUTC"),
    column("Version"),
    column("RegistradoPor"),
    schema="Organizacion",
)
_CLIENTE = table(
    "Cliente",
    column("IdEntidad"),
    column("IdCliente"),
    column("Nombres"),
    column("Apellidos"),
    column("RazonSocial"),
    schema="Clientes",
)

Tipo = Literal[
    "AsambleaGeneral", "ConsejoAdministracion", "ConsejoVigilancia", "Gerencia"
]
Cargo = Literal["Representante", "Vocal", "Gerente", "GerenteSubrogante", "Secretario"]
Calidad = Literal["Principal", "Suplente"]
NombreDignidad = Literal["Presidente", "Vicepresidente", "Secretario"]
Causa = Literal[
    "Renuncia",
    "Fallecimiento",
    "Remocion",
    "InasistenciaInjustificada",
    "FinPeriodo",
    "Otra",
]
Nombre = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Texto = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]
Referencia = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Detalle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
]
Motivo = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=10, max_length=300)
]
Identificador = Annotated[int, Field(gt=0, le=2147483647)]
Version = Annotated[int, Field(gt=0, le=2147483647)]


class _Entrada(CamelModel):
    model_config = ConfigDict(extra="forbid")


class ImpedimentoEntrada(_Entrada):
    codigo: Annotated[str, StringConstraints(min_length=1, max_length=30)]
    declarado: bool
    fecha_hecho: date | None = None
    gravedad: Literal["MuyGrave", "Grave", "Leve"] | None = None
    referencia: Referencia | None = None


class DeclaracionAlta(_Entrada):
    """Las respuestas a las preguntas de impedimentos del cargo."""

    impedimentos: Annotated[list[ImpedimentoEntrada], Field(max_length=40)]


class OrganoAlta(_Entrada):
    tipo: Tipo
    nombre: Nombre
    atribuciones: Texto
    modalidad_asamblea: Literal["Socios", "Representantes"] | None = None
    principales_estatuto: Annotated[int, Field(ge=1, le=100)]
    anios_periodo: Annotated[int, Field(ge=1, le=reglas.MAX_ANIOS)]
    antiguedad_minima_anios: Annotated[int, Field(ge=0, le=20)] | None = None


class OrganoGobierno(CamelModel):
    id_organo: int
    tipo: Tipo
    nombre: str
    atribuciones: str
    modalidad_asamblea: Literal["Socios", "Representantes"] | None
    principales_estatuto: int
    anios_periodo: int
    antiguedad_minima_anios: int | None = None
    estado: str
    version: int


class MiembroAlta(_Entrada):
    id_organo: Identificador
    id_cliente: Identificador
    cargo: Cargo
    calidad: Calidad | None = None
    id_principal: Identificador | None = None
    fecha_eleccion: date | None = None
    fecha_registro: date | None = None
    id_miembro_origen: Identificador | None = None
    completa_periodo: bool = False
    referencia_acta: Referencia | None = None
    es_historico: bool = False
    fecha_fin: date | None = None
    fecha_cese: date | None = None
    referencia_resolucion: Referencia | None = None
    # Solo en un período anterior de vocal principal: el puesto que tuvo
    dignidad: NombreDignidad | None = None
    declaracion: DeclaracionAlta | None = None


class MiembroRegistro(_Entrada):
    fecha_registro: date
    version: Version


class MiembroCese(_Entrada):
    fecha_cese: date
    causa: Causa
    detalle: Detalle | None = None
    version: Version


class MiembroAnulacion(_Entrada):
    motivo: Motivo
    version: Version


class DignidadAlta(_Entrada):
    dignidad: NombreDignidad
    desde: date
    referencia_resolucion: Referencia
    fecha_capacitacion: date | None = None
    version: Version


class DignidadCese(_Entrada):
    hasta: date
    version: Version


class MiembroGobierno(CamelModel):
    id_miembro: int | None
    id_dignidad: int | None
    id_organo: int
    id_cliente: int
    nombre: str
    cargo: Cargo
    calidad: Calidad | None
    id_principal: int | None
    fecha_eleccion: date | None
    fecha_registro: date | None
    vigente_desde: date | None
    fecha_fin: date | None
    fecha_cese: date | None
    causa_cese: Causa | None
    estado: reglas.Estado
    dignidad: NombreDignidad | None
    completa_periodo: bool
    # Asumió por el cese de su titular: anularlo devuelve al titular a su cargo
    asumio: bool
    version: int
    # Solo en la consulta; None: no se le exige
    expediente_completo: bool | None = None


class AvisoGobierno(CamelModel):
    codigo: str
    id_organo: int | None
    id_miembro: int | None
    parametros: dict[str, int | date | str]


class Gobierno(CamelModel):
    fecha: date
    organos: list[OrganoGobierno]
    miembros: list[MiembroGobierno]
    avisos: list[AvisoGobierno]


class MiembroConAvisos(CamelModel):
    miembro: MiembroGobierno
    avisos: list[AvisoGobierno]


class ResultadoCese(CamelModel):
    cesado: MiembroGobierno
    asume: MiembroGobierno | None
    avisos: list[AvisoGobierno]


class ResultadoAnulacion(CamelModel):
    id_miembro: int
    avisos: list[AvisoGobierno]


@dataclass(frozen=True)
class _Dignidad:
    id: int
    id_organo: int
    id_cliente: int
    id_miembro: int | None
    dignidad: Any
    desde: date
    hasta: date | None
    version: int

    def rige(self, fecha: date) -> bool:
        return self.desde <= fecha and (self.hasta is None or self.hasta > fecha)


router = APIRouter(
    prefix="/organizacion/gobierno",
    tags=["organizacion"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_auth),
        # La consulta muestra quién ocupa cada cargo: también queda en la bitácora
        trazar("ORG_GOBIERNO", _T_MIEMBRO, auditar=True),
    ],
)
Db = Annotated[Connection, Depends(cooperativa)]
Administra = Annotated[Usuario, Depends(require_roles("ADMIN"))]
Consulta = Annotated[Usuario, Depends(require_roles("ADMIN", "SUPERVISOR", "AUDITOR"))]
Id = Annotated[int, Path(gt=0, le=2147483647)]


def _expediente() -> Any:
    """expediente.py importa este módulo: se resuelve al usarlo."""
    from app.modules.organizacion import expediente

    return expediente


# --- Errores y transacción -------------------------------------------------------------


def _fechas(mensaje: str) -> Exception:
    return problema(422, "FECHAS_INCOHERENTES", mensaje)


def _datos(mensaje: str) -> Exception:
    return problema(422, "DATOS_INCOHERENTES", mensaje)


def _cambiado() -> Exception:
    return problema(
        409, "REGISTRO_CAMBIADO", "El registro cambió; vuelva a consultarlo."
    )


def _no_anulable(mensaje: str) -> Exception:
    return problema(409, "ANULACION_NO_PERMITIDA", mensaje)


def _ya_vigente(mensaje: str) -> Exception:
    return problema(409, "MIEMBRO_YA_VIGENTE", mensaje)


@contextmanager
def traducir_rechazos() -> Iterator[None]:
    try:
        yield
    except DBAPIError as error:
        texto = str(error.orig)
        if "UX_OrganoGobierno_Activo" in texto:
            raise problema(
                409, "ORGANO_DUPLICADO", "Ya existe un órgano activo de ese tipo."
            ) from None
        # Interbloqueo, espera agotada o choque con otro cambio simultáneo
        if any(f"({n})" in texto for n in ("1205", "1222", "2601", "2627")):
            raise _cambiado() from None
        raise


@contextmanager
def _operacion(
    accion: str,
    tabla: str,
    usuario: Usuario,
    request: Request,
    conn: Connection,
    id_registro: str | None = None,
) -> Iterator[Any]:
    with (
        auditar(
            accion, tabla, usuario, ip_cliente(request.scope), "GOB-I01", id_registro
        ) as registro,
        traducir_rechazos(),
        conn.begin(),
    ):
        yield registro


def _json(valor: Any) -> Any:
    return valor.isoformat() if isinstance(valor, date) else valor


def _auditable(m: reglas.Miembro) -> dict[str, Any]:
    return {
        "idMiembro": m.id,
        "idOrgano": m.id_organo,
        "idCliente": m.id_cliente,
        "cargo": m.cargo,
        "calidad": m.calidad,
        "idPrincipal": m.id_principal,
        "idMiembroOrigen": m.id_origen,
        "fechaEleccion": _json(m.eleccion),
        "fechaRegistro": _json(m.registro),
        "vigenteDesde": _json(m.desde),
        "fechaFin": _json(m.fin),
        "fechaCese": _json(m.cese),
    }


# --- Lecturas --------------------------------------------------------------------------


def _en_lotes[T: (int, str)](valores: Iterable[T]) -> Iterator[list[T]]:
    """SQL Server admite 2.100 parámetros por consulta."""
    orden = sorted(set(valores))
    for desde in range(0, len(orden), 900):
        yield orden[desde : desde + 900]


def _de_la_entidad(tabla: Any) -> Any:
    """Además del aislamiento de la base, cada lectura filtra su entidad."""
    return tabla.c.IdEntidad == id_actual()


def _organo_salida(f: Mapping[Any, Any]) -> OrganoGobierno:
    return OrganoGobierno(
        id_organo=f["IdOrgano"],
        tipo=f["Tipo"],
        nombre=f["Nombre"],
        atribuciones=f["Atribuciones"],
        modalidad_asamblea=f["ModalidadAsamblea"],
        principales_estatuto=f["PrincipalesEstatuto"],
        anios_periodo=f["AniosPeriodo"],
        antiguedad_minima_anios=f["AntiguedadMinimaAnios"],
        estado=f["Estado"],
        version=f["Version"],
    )


def _filas_organos(conn: Connection, *, bloquear: bool = False) -> list[Any]:
    consulta = select(_ORGANO)
    if bloquear:
        consulta = consulta.with_hint(_ORGANO, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
    consulta = consulta.where(_de_la_entidad(_ORGANO)).order_by(_ORGANO.c.IdOrgano)
    return list(conn.execute(consulta).mappings().all())


def _organos(filas: Sequence[Mapping[Any, Any]]) -> dict[int, reglas.Organo]:
    return {
        f["IdOrgano"]: reglas.Organo(
            f["IdOrgano"], f["Tipo"], f["ModalidadAsamblea"], f["AniosPeriodo"]
        )
        for f in filas
    }


def _bloquear(conn: Connection) -> dict[int, reglas.Organo]:
    """Los cambios de una entidad van de uno en uno: nada leído después caduca."""
    return _organos(_filas_organos(conn, bloquear=True))


def _miembros(conn: Connection) -> dict[int, tuple[reglas.Miembro, int]]:
    """Cada miembro con su versión. Lo anulado no cuenta para nada."""
    filas = conn.execute(
        select(_MIEMBRO).where(
            _de_la_entidad(_MIEMBRO), _MIEMBRO.c.FechaAnulacionUTC.is_(None)
        )
    ).mappings()
    return {
        f["IdMiembro"]: (
            reglas.Miembro(
                id=f["IdMiembro"],
                id_organo=f["IdOrgano"],
                id_cliente=f["IdCliente"],
                cargo=f["Cargo"],
                calidad=f["Calidad"],
                eleccion=f["FechaEleccion"],
                desde=f["VigenteDesde"],
                registro=f["FechaRegistro"],
                fin=f["FechaFin"],
                cese=f["FechaCese"],
                causa=f["CausaCese"],
                id_principal=f["IdPrincipal"],
                id_origen=f["IdMiembroOrigen"],
                completa=bool(f["CompletaPeriodo"]),
                historico=bool(f["EsHistorico"]),
                id_cierre=f["IdMiembroCierre"],
            ),
            f["Version"],
        )
        for f in filas.all()
    }


def _solo(miembros: Mapping[int, tuple[reglas.Miembro, int]]) -> list[reglas.Miembro]:
    return [m for m, _ in miembros.values()]


def _dignidades(conn: Connection) -> list[_Dignidad]:
    filas = conn.execute(
        select(_DIGNIDAD).where(
            _de_la_entidad(_DIGNIDAD), _DIGNIDAD.c.FechaAnulacionUTC.is_(None)
        )
    ).mappings()
    return [
        _Dignidad(
            f["IdDignidad"],
            f["IdOrgano"],
            f["IdCliente"],
            f["IdMiembro"],
            f["Dignidad"],
            f["Desde"],
            f["Hasta"],
            f["Version"],
        )
        for f in filas.all()
    ]


def _nombres(conn: Connection, clientes: set[int] | None = None) -> dict[int, str]:
    """Solo el nombre (K-DAT-06). Sin `clientes`, los de todos los registrados."""
    consulta = select(
        _CLIENTE.c.IdCliente,
        _CLIENTE.c.Nombres,
        _CLIENTE.c.Apellidos,
        _CLIENTE.c.RazonSocial,
    ).where(_de_la_entidad(_CLIENTE))
    if clientes is None:
        consultas = [
            consulta.where(
                or_(
                    _CLIENTE.c.IdCliente.in_(
                        select(_MIEMBRO.c.IdCliente).where(_de_la_entidad(_MIEMBRO))
                    ),
                    _CLIENTE.c.IdCliente.in_(
                        select(_DIGNIDAD.c.IdCliente).where(_de_la_entidad(_DIGNIDAD))
                    ),
                )
            )
        ]
    else:
        consultas = [
            consulta.where(_CLIENTE.c.IdCliente.in_(lote))
            for lote in _en_lotes(clientes)
        ]
    return {
        f["IdCliente"]: f["RazonSocial"]
        or " ".join(p.strip() for p in (f["Nombres"], f["Apellidos"]) if p)
        for c in consultas
        for f in conn.execute(c).mappings().all()
    }


def _organo(organos: Mapping[int, reglas.Organo], id_: int) -> reglas.Organo:
    if id_ not in organos:
        raise problema(404, "ORGANO_NO_ENCONTRADO", "El órgano no existe.")
    return organos[id_]


def _miembro(
    miembros: Mapping[int, tuple[reglas.Miembro, int]], id_: int
) -> reglas.Miembro:
    if id_ not in miembros:
        raise problema(404, "MIEMBRO_NO_ENCONTRADO", "El miembro no existe.")
    return miembros[id_][0]


def _con_version(
    miembros: Mapping[int, tuple[reglas.Miembro, int]], id_: int, version: int
) -> reglas.Miembro:
    m = _miembro(miembros, id_)
    if miembros[id_][1] != version or m.cese is not None:
        raise _cambiado()
    return m


# --- Respuestas ------------------------------------------------------------------------


def _salida(
    m: reglas.Miembro,
    version: int,
    nombres: Mapping[int, str],
    dignidad: _Dignidad | None,
    fecha: date,
) -> MiembroGobierno:
    return MiembroGobierno(
        id_miembro=m.id,
        id_dignidad=dignidad.id if dignidad else None,
        id_organo=m.id_organo,
        id_cliente=m.id_cliente,
        nombre=nombres.get(m.id_cliente, ""),
        cargo=m.cargo,  # type: ignore[arg-type]
        calidad=m.calidad,  # type: ignore[arg-type]
        id_principal=m.id_principal,
        fecha_eleccion=m.eleccion,
        fecha_registro=m.registro,
        vigente_desde=m.desde,
        fecha_fin=m.fin,
        fecha_cese=m.cese,
        causa_cese=m.causa,  # type: ignore[arg-type]
        estado=reglas.estado(m.desde, m.fin, m.cese, fecha),
        dignidad=dignidad.dignidad if dignidad else None,
        completa_periodo=m.completa,
        asumio=m.asumio,
        version=version,
    )


def _salida_secretario(d: _Dignidad, nombres: Mapping[int, str]) -> MiembroGobierno:
    """El secretario que no es vocal: solo existe su designación."""
    return MiembroGobierno(
        id_miembro=None,
        id_dignidad=d.id,
        id_organo=d.id_organo,
        id_cliente=d.id_cliente,
        nombre=nombres.get(d.id_cliente, ""),
        cargo="Secretario",
        calidad=None,
        id_principal=None,
        fecha_eleccion=d.desde,
        fecha_registro=None,
        vigente_desde=d.desde,
        fecha_fin=None,
        fecha_cese=d.hasta,
        causa_cese=None,
        estado="Vigente",
        dignidad=d.dignidad,
        completa_periodo=False,
        asumio=False,
        version=d.version,
    )


def _leer_miembro(conn: Connection, id_: int) -> tuple[reglas.Miembro, MiembroGobierno]:
    m, version = _miembros(conn)[id_]
    # De quien ya cesó, la que tenía su último día, igual que su estado
    dia = min(hoy(), m.cese - timedelta(days=1)) if m.cese else hoy()
    actual = next(
        (d for d in _dignidades(conn) if d.id_miembro == id_ and d.rige(dia)), None
    )
    return m, _salida(m, version, _nombres(conn, {m.id_cliente}), actual, hoy())


def _avisos(avisos: Sequence[reglas.Aviso]) -> list[AvisoGobierno]:
    return [
        AvisoGobierno(
            codigo=a.codigo,
            id_organo=a.id_organo,
            id_miembro=a.id_miembro,
            parametros=a.parametros,
        )
        for a in avisos
    ]


# --- Reglas con datos ------------------------------------------------------------------


def _exigir_pasada(*fechas: date | None) -> None:
    if any(f is not None and f > hoy() for f in fechas):
        raise _fechas("Solo se registran hechos ocurridos: la fecha es futura.")


def _exigir_cliente(conn: Connection, id_cliente: int) -> None:
    if not _nombres(conn, {id_cliente}):
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "No se encontró el cliente.")


def _misma_plaza(a: reglas.Miembro, b: reglas.Miembro) -> bool:
    """Un vocal lo es de un solo consejo a la vez; en lo demás, por órgano."""
    if a.cargo == "Vocal" and b.cargo == "Vocal":
        return True
    return a.id_organo == b.id_organo


def _periodos(
    miembros: Sequence[reglas.Miembro],
    organos: Mapping[int, reglas.Organo],
    nuevo: reglas.Miembro,
    inicio: date,
) -> list[reglas.Periodo]:
    return [
        reglas.periodo(m, organos[m.id_organo].anios, inicio)
        for m in miembros
        if m.id != nuevo.id
        and m.id_cliente == nuevo.id_cliente
        and reglas.cuenta_periodo(m)
    ]


def _exigir_representante(
    miembros: Sequence[reglas.Miembro],
    organos: Mapping[int, reglas.Organo],
    id_cliente: int,
    fecha: date,
) -> None:
    """K-GOB-57: con asamblea de representantes, antes debe ganar esa elección."""
    asambleas = {o.id for o in organos.values() if o.modalidad == "Representantes"}
    if not asambleas:
        return
    if not any(
        m.id_organo in asambleas
        and m.id_cliente == id_cliente
        and m.calidad == "Principal"
        and not m.historico
        # Quien asumió como principal fue elegido como suplente
        and (inicio := m.eleccion or m.desde) is not None
        and inicio <= fecha
        and (m.cese is None or m.cese > fecha)
        and (m.fin is None or m.fin >= fecha)
        for m in miembros
    ):
        raise problema(
            409,
            "REQUIERE_REPRESENTANTE",
            "Para reelegirse como vocal debe constar elegido como representante.",
        )


def _exigir_reeleccion(
    miembros: Sequence[reglas.Miembro],
    organos: Mapping[int, reglas.Organo],
    nuevo: reglas.Miembro,
) -> list[reglas.Aviso]:
    """K-GOB-54, K-GOB-56 y K-GOB-57. Devuelve el aviso de lo que no cuenta."""
    inicio = nuevo.desde or nuevo.eleccion
    if nuevo.cargo != "Vocal" or inicio is None:
        return []
    anios = organos[nuevo.id_organo].anios
    propio = reglas.Periodo(
        inicio, nuevo.fin or reglas.sumar_anios(inicio, anios), anios
    )
    anteriores = _periodos(miembros, organos, nuevo, inicio)
    principal = nuevo.calidad == "Principal" and not nuevo.completa
    if not reglas.reeleccion_permitida(propio, anteriores, principal):
        raise problema(
            409,
            "REELECCION_NO_PERMITIDA",
            "Ya cumplió dos períodos seguidos: debe pasar un período completo.",
        )
    if not principal:
        return []
    if reglas.serie_de(propio, anteriores)[0]:
        _exigir_representante(
            miembros, organos, nuevo.id_cliente, nuevo.eleccion or inicio
        )
    if any(
        m.id != nuevo.id
        and m.id_cliente == nuevo.id_cliente
        and m.cargo == "Vocal"
        and m.desde is not None
        and m.desde < inicio
        and m.desde != m.cese
        and not reglas.cuenta_periodo(m)
        and reglas.sumar_anios(m.cese or inicio, anios) > inicio
        for m in miembros
    ):
        return [
            reglas.Aviso(
                "PERIODO_PREVIO_NO_CUENTA", nuevo.id_organo, nuevo.id or None, {}
            )
        ]
    return []


def _exigir_plaza_libre(
    miembros: Sequence[reglas.Miembro], nuevo: reglas.Miembro
) -> list[reglas.Miembro]:
    """Rechaza lo que se cruza con otro cargo de la persona. Devuelve los propios
    períodos ya vencidos, que terminan al registrarse el nuevo."""
    vencidos = []
    fin = nuevo.cese
    for m in miembros:
        if (
            m.id == nuevo.id
            or m.id_cliente != nuevo.id_cliente
            or not _misma_plaza(m, nuevo)
        ):
            continue
        if m.desde is None:
            if m.cese is None and not nuevo.historico:
                raise _ya_vigente("Ya tiene un cargo pendiente de registro.")
            continue
        if nuevo.desde is None:
            continue  # se comprueba al anotar el registro
        if (
            m.cese is None
            and not nuevo.historico
            and m.fin is not None
            and m.fin <= nuevo.desde
        ):
            vencidos.append(m)
            continue
        if nuevo.desde < (m.cese or date.max) and m.desde < (fin or date.max):
            raise _ya_vigente("Ya tiene un cargo vigente en esas fechas.")
    return vencidos


def _exigir_origen(
    miembros: Mapping[int, reglas.Miembro],
    nuevo: reglas.Miembro,
    origen: reglas.Miembro,
    titular: reglas.Miembro,
) -> list[reglas.Miembro]:
    """A quién reemplaza en la plaza de `titular`: a él o a quien la cubrió. Devuelve a
    quien sigue en funciones ya vencido."""
    if (origen.id_organo, origen.cargo, origen.calidad) != (
        nuevo.id_organo,
        nuevo.cargo,
        nuevo.calidad,
    ) or origen.desde is None:
        raise _datos("El reemplazo debe ocupar el mismo cargo del mismo órgano.")
    desde, fin = nuevo.desde, titular.fin
    vencidos = []
    for m in miembros.values():
        if (
            m.id_origen is None
            or m.cese is not None
            or m.id in (nuevo.id, origen.id)
            or reglas.titular(miembros[m.id_origen], miembros) is not titular
        ):
            continue
        # Un temporal deja paso cuando se cumplen sus días
        if not reglas.es_temporal(m, titular) or (
            desde is not None and m.fin is not None and m.fin > desde
        ):
            raise _ya_vigente("Esa persona ya tiene su reemplazo.")
        vencidos.append(m)
    if nuevo.completa and (
        titular.cese is None
        or titular.causa == "FinPeriodo"
        or fin is None
        or titular.cese >= fin
        or (desde is not None and desde >= fin)
        or (origen.cese is None and not reglas.es_temporal(origen, titular))
        or (origen.cese is not None and origen.cese >= fin)
    ):
        raise _datos("No queda período por completar.")
    if desde is None:
        return []
    if origen.cese is not None:
        if origen.cese > desde:
            raise _fechas("El reemplazo empieza antes del cese.")
        return vencidos
    if origen.fin is None or origen.fin > desde:
        raise _ya_vigente("Registre antes el cese de quien se reemplaza.")
    return [*vencidos, origen]


def _habilitar(
    miembros: Mapping[int, tuple[reglas.Miembro, int]],
    organos: Mapping[int, reglas.Organo],
    nuevo: reglas.Miembro,
) -> tuple[reglas.Miembro, list[reglas.Miembro], list[reglas.Aviso]]:
    """(miembro con su fin, a quién se cierra por fin de período, avisos)."""
    todos = _solo(miembros)
    vencidos = _exigir_plaza_libre(todos, nuevo)
    origen = _miembro(miembros, nuevo.id_origen) if nuevo.id_origen else None
    titular = None
    if origen is not None:
        por_id = {m.id: m for m in todos}
        titular = reglas.titular(origen, por_id)
        vencidos += [
            m
            for m in _exigir_origen(por_id, nuevo, origen, titular)
            if m not in vencidos
        ]
    temporal = False
    if nuevo.desde is not None:
        fin, temporal = reglas.fin_de_periodo(
            nuevo.desde,
            organos[nuevo.id_organo],
            nuevo.cargo,
            nuevo.calidad,
            nuevo.completa,
            titular,
        )
        # Cubrir unos días tampoco es un período propio
        nuevo = replace(nuevo, fin=fin, completa=nuevo.completa or temporal)
    avisos = _exigir_reeleccion(todos, organos, nuevo)
    if temporal:
        avisos.append(
            reglas.Aviso(
                "REEMPLAZO_TEMPORAL",
                nuevo.id_organo,
                nuevo.id or None,
                {"fechaFin": nuevo.fin, "maximoDias": reglas.DIAS_REEMPLAZO},
            )
        )
    return nuevo, vencidos, avisos


def _exigir_sin_secretaria(conn: Connection, nuevo: reglas.Miembro) -> None:
    """El secretario que no es vocal deja antes esa designación: no ocupa dos filas."""
    if nuevo.cargo == "Vocal" and any(
        d.id_miembro is None
        and d.hasta is None
        and (d.id_organo, d.id_cliente) == (nuevo.id_organo, nuevo.id_cliente)
        for d in _dignidades(conn)
    ):
        raise _ya_vigente("Ya es el secretario del consejo.")


def _exigir_coherencia(datos: MiembroAlta, organo: reglas.Organo) -> None:
    if organo.tipo not in reglas.ORGANOS_DE[datos.cargo]:
        raise _datos("Ese cargo no corresponde al órgano.")
    if datos.declaracion is not None and (
        datos.es_historico or datos.cargo == "Secretario"
    ):
        raise _datos("Ni un período anterior ni el secretario llevan declaración.")
    if datos.dignidad is not None and not (
        datos.es_historico and datos.cargo == "Vocal" and datos.calidad == "Principal"
    ):
        raise _datos("Solo un período anterior de vocal principal indica su puesto.")
    designa = datos.cargo == "Secretario" or datos.dignidad is not None
    if designa != (datos.referencia_resolucion is not None):
        raise _datos("La resolución acompaña siempre, y solo, a una designación.")
    if datos.cargo == "Representante" and organo.modalidad != "Representantes":
        raise _datos("La asamblea no es de representantes.")
    if datos.cargo in ("Representante", "Vocal"):
        if datos.calidad is None:
            raise _datos("Indique si es principal o suplente.")
        if datos.fecha_eleccion is None and not datos.es_historico:
            raise _fechas("Falta la fecha de elección.")
    elif datos.calidad == "Suplente":
        raise _datos("Ese cargo no tiene suplentes.")
    if datos.calidad == "Suplente":
        if datos.id_principal is None and not datos.es_historico:
            raise _datos("Indique de quién es suplente.")
    elif datos.id_principal is not None:
        raise _datos("Solo un suplente indica a su principal.")
    if (
        datos.completa_periodo
        and datos.id_miembro_origen is None
        and not datos.es_historico
    ):
        raise _datos("Indique de quién completa el período.")


def _exigir_fechas(datos: MiembroAlta) -> None:
    _exigir_pasada(datos.fecha_eleccion, datos.fecha_registro)
    eleccion, registro = datos.fecha_eleccion, datos.fecha_registro
    if eleccion and registro and registro < eleccion:
        raise _fechas("El registro es anterior a la elección.")
    if not datos.es_historico:
        if datos.fecha_fin or datos.fecha_cese:
            raise _fechas("Solo un período anterior lleva fecha de fin o de cese.")
        return
    if datos.id_miembro_origen is not None:
        raise _datos("Un período anterior no indica a quién reemplaza.")
    if registro is None or datos.fecha_fin is None:
        raise _fechas("Un período anterior necesita fecha de registro y de fin.")
    if not (
        registro < datos.fecha_fin <= reglas.sumar_anios(registro, reglas.MAX_ANIOS)
    ):
        raise _fechas("El período dura como máximo cuatro años.")
    if datos.fecha_cese and datos.fecha_cese < registro:
        raise _fechas("El cese es anterior al registro.")
    _exigir_pasada(datos.fecha_cese or datos.fecha_fin)


def _exigir_principal(
    miembros: Mapping[int, tuple[reglas.Miembro, int]], nuevo: reglas.Miembro
) -> None:
    if nuevo.id_principal is None:
        return
    p = _miembro(miembros, nuevo.id_principal)
    if (p.id_organo, p.cargo, p.calidad) != (
        nuevo.id_organo,
        nuevo.cargo,
        "Principal",
    ) or p.id_cliente == nuevo.id_cliente:
        raise _datos("El principal debe ser otra persona del mismo cargo y órgano.")
    if p.cese is not None and not nuevo.historico:
        if nuevo.id:  # quedó pendiente cuando cesó su principal
            raise _datos(
                "Su principal ya cesó: registre el cese de esta suplencia y dé de alta a "
                "la persona como principal que completa el período."
            )
        raise _datos("Ese principal ya cesó.")


# --- Escrituras ------------------------------------------------------------------------


def _insertar(conn: Connection, m: reglas.Miembro, usuario: Usuario, **otros) -> int:
    return conn.execute(
        insert(_MIEMBRO)
        .values(
            IdOrgano=m.id_organo,
            IdCliente=m.id_cliente,
            Cargo=m.cargo,
            Calidad=m.calidad,
            IdPrincipal=m.id_principal,
            FechaEleccion=m.eleccion,
            FechaRegistro=m.registro,
            VigenteDesde=m.desde,
            FechaFin=m.fin,
            FechaCese=m.cese,
            CausaCese=m.causa,
            IdMiembroOrigen=m.id_origen,
            CompletaPeriodo=m.completa,
            EsHistorico=m.historico,
            RegistradoPor=exigir_id_interno(usuario.interno()),
            **otros,
        )
        .returning(_MIEMBRO.c.IdMiembro)
    ).scalar_one()


def _actualizar(conn: Connection, id_: int, **valores: Any) -> None:
    conn.execute(
        update(_MIEMBRO)
        .where(_de_la_entidad(_MIEMBRO), _MIEMBRO.c.IdMiembro == id_)
        .values(**valores, Version=_MIEMBRO.c.Version + 1)
    )


def _actualizar_dignidad(conn: Connection, id_: int, **valores: Any) -> None:
    conn.execute(
        update(_DIGNIDAD)
        .where(_de_la_entidad(_DIGNIDAD), _DIGNIDAD.c.IdDignidad == id_)
        .values(**valores, Version=_DIGNIDAD.c.Version + 1)
    )


def _cerrar_dignidad(conn: Connection, d: _Dignidad, hasta: date) -> None:
    if hasta < d.desde:
        raise _fechas("La designación empezó después de esa fecha.")
    _actualizar_dignidad(conn, d.id, Hasta=hasta)


def _cesar(
    conn: Connection,
    m: reglas.Miembro,
    fecha: date,
    causa: str,
    detalle: str | None = None,
    cierre: int | None = None,
) -> None:
    """Quien deja el cargo deja también su dignidad. `cierre`: el registro que nace de
    este cese; si se anula, el cese se deshace."""
    _actualizar(
        conn,
        m.id,
        FechaCese=fecha,
        CausaCese=causa,
        DetalleCese=detalle,
        IdMiembroCierre=cierre,
    )
    for d in _dignidades(conn):
        if d.id_miembro == m.id and d.hasta is None:
            _cerrar_dignidad(conn, d, fecha)


def _confirmar(
    registro: Any,
    conn: Connection,
    id_: int,
    despues: dict[str, Any],
    antes: dict[str, Any] | None = None,
) -> None:
    """El evento queda en la misma transacción: sin auditoría no hay cambio."""
    registro.id_registro = str(id_)
    registro.confirmar(conn, cambios={"antes": antes, "despues": despues})


# --- Dignidades ------------------------------------------------------------------------


def _exigir_puesto(organo: reglas.Organo, dignidad: str) -> None:
    if dignidad not in reglas.DIGNIDADES_DE.get(organo.tipo, frozenset()):
        raise problema(409, "REQUISITO_DIGNIDAD", "Ese órgano no tiene esa dignidad.")


def _serie_del_puesto(
    dignidades: Sequence[_Dignidad], actual: _Dignidad, anios: int
) -> tuple[reglas.Periodo, list[reglas.Periodo]]:
    """(la designación, las demás de la misma persona en el mismo puesto). La que sigue a
    otra del mismo miembro sin un día de por medio es la misma."""
    suyas = [
        d
        for d in dignidades
        if d.id != actual.id
        and (d.id_organo, d.id_cliente, d.dignidad)
        == (actual.id_organo, actual.id_cliente, actual.dignidad)
        and d.desde != d.hasta
    ]
    tramos: list[list[_Dignidad]] = []
    for d in sorted([*suyas, actual], key=lambda d: (d.desde, d.id)):
        previa = tramos[-1][-1] if tramos else None
        if (
            previa is not None
            and d.id_miembro is not None
            and previa.id_miembro == d.id_miembro
            and previa.hasta == d.desde
        ):
            tramos[-1].append(d)
        else:
            tramos.append([d])
    propio = next(t for t in tramos if actual in t)
    return (
        reglas.Periodo(propio[0].desde, reglas.sumar_anios(actual.desde, anios), anios),
        [
            reglas.Periodo(t[0].desde, t[-1].hasta or actual.desde, anios)
            for t in tramos
            if t is not propio
        ],
    )


def _exigir_requisitos(
    conn: Connection,
    organo: reglas.Organo,
    m: reglas.Miembro,
    datos: DignidadAlta,
    dignidades: Sequence[_Dignidad],
) -> None:
    """K-GOB-55, K-GOB-56 y K-GOB-67."""

    def falta(mensaje: str) -> Exception:
        return problema(409, "REQUISITO_DIGNIDAD", mensaje)

    _exigir_puesto(organo, datos.dignidad)
    if not m.en_cargo(datos.desde):
        raise falta("La persona no estaba en el cargo en esa fecha.")
    de_su_seno = datos.dignidad != "Secretario" or organo.tipo == reglas.VIGILANCIA
    if de_su_seno and m.calidad != "Principal":
        raise falta("Debe ser vocal principal del consejo.")
    if datos.dignidad == "Secretario" or m.historico:
        return
    socio = socios.socio_desde(conn, m.id_cliente)
    if socio is None:
        raise falta("No consta desde cuándo es cliente con aportaciones.")
    if reglas.sumar_anios(socio, reglas.ANIOS_SOCIO) > datos.desde:
        raise falta("Requiere dos años de antigüedad antes de su elección.")
    if datos.fecha_capacitacion is None or datos.fecha_capacitacion >= datos.desde:
        raise falta("Requiere una capacitación anterior a la posesión.")
    propio, anteriores = _serie_del_puesto(
        dignidades,
        _Dignidad(
            0,
            organo.id,
            m.id_cliente,
            m.id,
            datos.dignidad,
            datos.desde,
            None,
            1,
        ),
        organo.anios,
    )
    if not reglas.reeleccion_permitida(propio, anteriores, principal=True):
        raise problema(
            409,
            "REELECCION_NO_PERMITIDA",
            "Esa dignidad admite una sola reelección.",
        )


def _designar(
    conn: Connection,
    dignidades: Sequence[_Dignidad],
    nueva: _Dignidad,
    usuario: Usuario,
    resolucion: str,
    capacitacion: date | None = None,
) -> tuple[int, list[int]]:
    """(id, designaciones que cierra). Un puesto por persona y una persona por puesto."""
    cerradas = []
    for d in dignidades:
        mismo_puesto = d.dignidad == nueva.dignidad
        if d.id_organo != nueva.id_organo or not (
            mismo_puesto or d.id_cliente == nueva.id_cliente
        ):
            continue
        if d.hasta is None and nueva.hasta is None:
            _cerrar_dignidad(conn, d, nueva.desde)
            cerradas.append(d.id)
        elif (
            d.desde != d.hasta
            and nueva.desde < (d.hasta or date.max)
            and d.desde < (nueva.hasta or date.max)
        ):
            raise _fechas(
                "Ese puesto estaba ocupado en esas fechas."
                if mismo_puesto
                else "La persona ya tenía otro puesto del órgano en esas fechas."
            )
    id_ = conn.execute(
        insert(_DIGNIDAD)
        .values(
            IdOrgano=nueva.id_organo,
            IdCliente=nueva.id_cliente,
            IdMiembro=nueva.id_miembro,
            Dignidad=nueva.dignidad,
            Desde=nueva.desde,
            Hasta=nueva.hasta,
            ReferenciaResolucion=resolucion,
            FechaCapacitacion=capacitacion,
            RegistradoPor=exigir_id_interno(usuario.interno()),
        )
        .returning(_DIGNIDAD.c.IdDignidad)
    ).scalar_one()
    return id_, cerradas


def _auditable_dignidad(d: _Dignidad, id_: int, cerradas: list[int]) -> dict[str, Any]:
    return {
        "idDignidad": id_,
        "idOrgano": d.id_organo,
        "idCliente": d.id_cliente,
        "idMiembro": d.id_miembro,
        "dignidad": d.dignidad,
        "desde": _json(d.desde),
        "hasta": _json(d.hasta),
        "designacionesCerradas": cerradas,
    }


def _designar_anterior(
    conn: Connection,
    organo: reglas.Organo,
    m: reglas.Miembro,
    dignidad: NombreDignidad,
    resolucion: str,
    usuario: Usuario,
) -> dict[str, Any]:
    """El puesto que tuvo en un período anterior, con las mismas fechas. Es un hecho: no
    se le exigen los requisitos de hoy."""
    _exigir_puesto(organo, dignidad)
    assert m.desde is not None  # nosec B101 - lo exige _exigir_fechas
    nueva = _Dignidad(0, organo.id, m.id_cliente, m.id, dignidad, m.desde, m.cese, 1)
    id_, cerradas = _designar(conn, _dignidades(conn), nueva, usuario, resolucion)
    return _auditable_dignidad(nueva, id_, cerradas)


def _alta_secretario(
    conn: Connection,
    registro: Any,
    datos: MiembroAlta,
    organo: reglas.Organo,
    usuario: Usuario,
) -> MiembroConAvisos:
    """Solo Administración admite un secretario que no es vocal."""
    if organo.tipo != reglas.ADMINISTRACION:
        raise problema(
            409, "REQUISITO_DIGNIDAD", "Debe ser vocal principal del consejo."
        )
    if (
        datos.calidad is not None
        or datos.id_miembro_origen is not None
        or datos.completa_periodo
        or datos.referencia_acta is not None
        or (datos.fecha_eleccion and datos.fecha_registro)
    ):
        raise _datos(
            "Un secretario que no es vocal solo lleva su fecha de designación y su "
            "resolución."
        )
    desde = datos.fecha_eleccion or datos.fecha_registro
    if desde is None:
        raise _fechas("Falta la fecha de designación.")
    assert datos.referencia_resolucion is not None  # nosec B101 - _exigir_coherencia
    hasta = (datos.fecha_cese or datos.fecha_fin) if datos.es_historico else None
    if hasta is None and any(
        m.id_cliente == datos.id_cliente
        and m.id_organo == organo.id
        and m.en_cargo(desde)
        for m in _solo(_miembros(conn))
    ):
        raise _ya_vigente("Es vocal del consejo: desígnelo desde su registro.")
    dignidades = _dignidades(conn)
    if hasta is None and any(
        d.id_cliente == datos.id_cliente
        and d.id_organo == organo.id
        and d.dignidad == "Secretario"
        and d.hasta is None
        for d in dignidades
    ):
        raise _ya_vigente("Ya es el secretario del consejo.")
    nueva = _Dignidad(
        0, organo.id, datos.id_cliente, None, "Secretario", desde, hasta, 1
    )
    id_, cerradas = _designar(
        conn, dignidades, nueva, usuario, datos.referencia_resolucion
    )
    registro.sustituir("ORG_DIGNIDAD_DESIGNADA", _T_DIGNIDAD, str(id_))
    _confirmar(registro, conn, id_, _auditable_dignidad(nueva, id_, cerradas))
    return MiembroConAvisos(
        miembro=_salida_secretario(
            replace(nueva, id=id_), _nombres(conn, {datos.id_cliente})
        ),
        avisos=[],
    )


# --- Rutas -----------------------------------------------------------------------------


def _excedidos(
    miembros: Sequence[reglas.Miembro],
    organos: Mapping[int, reglas.Organo],
    fecha: date,
) -> list[reglas.Aviso]:
    """Un período anterior cargado después puede revelar una reelección de más."""
    avisos = []
    for m in miembros:
        if m.historico or not reglas.cuenta_periodo(m) or not m.en_cargo(fecha):
            continue
        anios = organos[m.id_organo].anios
        propio = reglas.periodo(m, anios, fecha)
        antes, _ = reglas.serie_de(
            propio, _periodos(miembros, organos, m, propio.inicio)
        )
        if antes >= reglas.MAX_PERIODOS:
            avisos.append(
                reglas.Aviso(
                    "REELECCION_EXCEDIDA", m.id_organo, m.id, {"periodos": antes + 1}
                )
            )
    return avisos


def _puestos_excedidos(
    miembros: Mapping[int, tuple[reglas.Miembro, int]],
    organos: Mapping[int, reglas.Organo],
    dignidades: Sequence[_Dignidad],
    fecha: date,
) -> list[reglas.Aviso]:
    """Lo mismo para la presidencia y la vicepresidencia de quien las ocupa."""
    avisos = []
    for d in dignidades:
        if (
            d.dignidad == "Secretario"
            or d.id_miembro is None
            or d.id_miembro not in miembros
            or miembros[d.id_miembro][0].historico
            or not d.rige(fecha)
        ):
            continue
        propio, otros = _serie_del_puesto(dignidades, d, organos[d.id_organo].anios)
        antes, _ = reglas.serie_de(propio, otros)
        if antes >= reglas.MAX_PERIODOS:
            avisos.append(
                reglas.Aviso(
                    "REELECCION_EXCEDIDA",
                    d.id_organo,
                    d.id_miembro,
                    {"periodos": antes + 1, "dignidad": d.dignidad},
                )
            )
    return avisos


@router.get("", response_model=Gobierno)
def consultar_gobierno(
    conn: Db,
    _usuario: Consulta,
    fecha: Annotated[date | None, Query()] = None,
) -> Gobierno:
    """Órganos, miembros vigentes o pendientes de registro ese día, y avisos."""
    corte = fecha or hoy()
    # Sin bloqueo: leyendo antes lo que depende de otra tabla, un alta confirmada a mitad de
    # la consulta no deja una dignidad sin su miembro ni un miembro sin su órgano
    todas = _dignidades(conn)
    miembros = _miembros(conn)
    filas = _filas_organos(conn)
    organos = _organos(filas)
    dignidades = [d for d in todas if d.rige(corte)]
    nombres = _nombres(conn)
    de_miembro = {d.id_miembro: d for d in dignidades if d.id_miembro is not None}
    todos = _solo(miembros)
    activos = [organos[f["IdOrgano"]] for f in filas if f["Estado"] == "A"]
    visibles = [
        (m, version) for m, version in miembros.values() if reglas.visible(m, corte)
    ]
    completos: dict[int, bool] = {}
    del_expediente: list[AvisoGobierno] = []
    # De un día pasado no se afirma nada del expediente: se mira con lo de hoy
    if corte >= hoy():
        completos, del_expediente = _expediente().resumen_gobierno(
            conn, [m.id for m, _ in visibles], miembros, filas, todas
        )
    return Gobierno(
        fecha=corte,
        organos=[_organo_salida(f) for f in filas if f["Estado"] == "A"],
        miembros=[
            _salida(m, version, nombres, de_miembro.get(m.id), corte).model_copy(
                update={"expediente_completo": completos.get(m.id)}
            )
            for m, version in visibles
        ]
        + [_salida_secretario(d, nombres) for d in dignidades if d.id_miembro is None],
        avisos=_avisos(
            [
                *reglas.avisos_de_composicion(
                    activos, todos, socios.total(conn), corte
                ),
                *_excedidos(todos, organos, corte),
                *_puestos_excedidos(miembros, organos, todas, corte),
            ]
        )
        + del_expediente,
    )


@router.post("/organos", status_code=201, response_model=OrganoGobierno)
def crear_organo(
    datos: OrganoAlta, request: Request, usuario: Administra, conn: Db
) -> OrganoGobierno:
    with _operacion("ORG_ORGANO_CREADO", _T_ORGANO, usuario, request, conn) as registro:
        if (datos.tipo == reglas.ASAMBLEA) != (datos.modalidad_asamblea is not None):
            raise _datos("La modalidad corresponde solo a la asamblea.")
        id_ = conn.execute(
            insert(_ORGANO)
            .values(
                Tipo=datos.tipo,
                Nombre=datos.nombre,
                Atribuciones=datos.atribuciones,
                ModalidadAsamblea=datos.modalidad_asamblea,
                PrincipalesEstatuto=datos.principales_estatuto,
                AniosPeriodo=datos.anios_periodo,
                AntiguedadMinimaAnios=datos.antiguedad_minima_anios,
                RegistradoPor=exigir_id_interno(usuario.interno()),
            )
            .returning(_ORGANO.c.IdOrgano)
        ).scalar_one()
        creado = next(f for f in _filas_organos(conn) if f["IdOrgano"] == id_)
        _confirmar(
            registro,
            conn,
            id_,
            {
                "idOrgano": id_,
                "tipo": datos.tipo,
                "modalidadAsamblea": datos.modalidad_asamblea,
                "principalesEstatuto": datos.principales_estatuto,
                "aniosPeriodo": datos.anios_periodo,
                "antiguedadMinimaAnios": datos.antiguedad_minima_anios,
            },
        )
        return _organo_salida(creado)


@router.post("/miembros", status_code=201, response_model=MiembroConAvisos)
def registrar_miembro(
    datos: MiembroAlta, request: Request, usuario: Administra, conn: Db
) -> MiembroConAvisos:
    """Alta de un titular, un suplente, un período anterior o un secretario."""
    exige = not datos.es_historico and datos.cargo != "Secretario"
    previo = _expediente().previo(conn, datos.id_cliente) if exige else None
    with _operacion(
        "ORG_MIEMBRO_CREADO", _T_MIEMBRO, usuario, request, conn
    ) as registro:
        organos = _bloquear(conn)
        organo = _organo(organos, datos.id_organo)
        _exigir_cliente(conn, datos.id_cliente)
        _exigir_coherencia(datos, organo)
        _exigir_fechas(datos)
        if datos.cargo == "Secretario":
            return _alta_secretario(conn, registro, datos, organo, usuario)
        cese = (datos.fecha_cese or datos.fecha_fin) if datos.es_historico else None
        nuevo = reglas.Miembro(
            id=0,
            id_organo=organo.id,
            id_cliente=datos.id_cliente,
            cargo=datos.cargo,
            calidad=datos.calidad or "Principal",
            eleccion=datos.fecha_eleccion,
            desde=datos.fecha_registro,
            registro=datos.fecha_registro,
            fin=datos.fecha_fin,
            cese=cese,
            causa="FinPeriodo" if cese and cese == datos.fecha_fin else None,
            id_principal=datos.id_principal,
            id_origen=datos.id_miembro_origen,
            completa=datos.completa_periodo,
            historico=datos.es_historico,
        )
        miembros = _miembros(conn)
        _exigir_principal(miembros, nuevo)
        vencidos: list[reglas.Miembro] = []
        avisos: list[reglas.Aviso] = []
        pendientes: list[str] = []
        if nuevo.historico:
            # Es un hecho ya ocurrido: se guarda aunque revele una reelección de más
            _exigir_plaza_libre(_solo(miembros), nuevo)
        else:
            _exigir_sin_secretaria(conn, nuevo)
            nuevo, vencidos, avisos = _habilitar(miembros, organos, nuevo)
            pendientes = _expediente().exigir_alta_miembro(
                conn, previo, nuevo, datos.declaracion, vencidos
            )
        id_ = _insertar(conn, nuevo, usuario, ReferenciaActa=datos.referencia_acta)
        for m in vencidos:
            _cesar(conn, m, nuevo.desde or hoy(), "FinPeriodo", cierre=id_)
        id_declaracion = None
        if datos.declaracion is not None:
            id_declaracion = _expediente().guardar_declaracion(
                conn, "miembros", id_, datos.declaracion, "Alta", usuario
            )
        avisos += [reglas.Aviso(c, organo.id, id_, {}) for c in pendientes]
        designacion = None
        if datos.dignidad is not None and datos.referencia_resolucion is not None:
            designacion = _designar_anterior(
                conn,
                organo,
                replace(nuevo, id=id_),
                datos.dignidad,
                datos.referencia_resolucion,
                usuario,
            )
        guardado, salida = _leer_miembro(conn, id_)
        _confirmar(
            registro,
            conn,
            id_,
            _auditable(guardado)
            | {
                "periodosCerrados": [m.id for m in vencidos],
                "designacion": designacion,
                "idDeclaracion": id_declaracion,
            },
        )
        return MiembroConAvisos(
            miembro=salida,
            avisos=_avisos([replace(a, id_miembro=id_) for a in avisos]),
        )


@router.post("/miembros/{id_miembro}/registro", response_model=MiembroConAvisos)
def anotar_registro(
    id_miembro: Id,
    datos: MiembroRegistro,
    request: Request,
    usuario: Administra,
    conn: Db,
) -> MiembroConAvisos:
    """La vigencia corre desde esta fecha y se vuelven a comprobar las reglas; quien
    asumió ya ejerce y solo completa el dato."""
    previo = _expediente().previo(conn, id_miembro=id_miembro)
    with _operacion(
        "ORG_MIEMBRO_HABILITADO", _T_MIEMBRO, usuario, request, conn, str(id_miembro)
    ) as registro:
        organos = _bloquear(conn)
        miembros = _miembros(conn)
        antes = _con_version(miembros, id_miembro, datos.version)
        if antes.registro is not None:
            raise _cambiado()
        _exigir_pasada(datos.fecha_registro)
        if antes.eleccion and datos.fecha_registro < antes.eleccion:
            raise _fechas("El registro es anterior a la elección.")
        vencidos: list[reglas.Miembro] = []
        avisos: list[reglas.Aviso] = []
        if antes.desde is not None:
            # Quien asumió ya ejerce: su vigencia y su fin no cambian
            if datos.fecha_registro < antes.desde:
                raise _fechas("El registro es anterior al día en que asumió.")
            pendientes = _expediente().exigir_registro(
                conn, previo, antes, [], ya_ejerce=True
            )
            _actualizar(conn, id_miembro, FechaRegistro=datos.fecha_registro)
        else:
            _exigir_principal(miembros, antes)
            _exigir_sin_secretaria(conn, antes)
            nuevo, vencidos, avisos = _habilitar(
                miembros,
                organos,
                replace(
                    antes, registro=datos.fecha_registro, desde=datos.fecha_registro
                ),
            )
            pendientes = _expediente().exigir_registro(
                conn, previo, nuevo, vencidos, ya_ejerce=False
            )
            for m in vencidos:
                _cesar(conn, m, datos.fecha_registro, "FinPeriodo", cierre=id_miembro)
            _actualizar(
                conn,
                id_miembro,
                FechaRegistro=nuevo.registro,
                VigenteDesde=nuevo.desde,
                FechaFin=nuevo.fin,
                CompletaPeriodo=nuevo.completa,
            )
        guardado, salida = _leer_miembro(conn, id_miembro)
        _confirmar(
            registro,
            conn,
            id_miembro,
            _auditable(guardado) | {"periodosCerrados": [m.id for m in vencidos]},
            _auditable(antes),
        )
        avisos += [reglas.Aviso(c, antes.id_organo, id_miembro, {}) for c in pendientes]
        return MiembroConAvisos(miembro=salida, avisos=_avisos(avisos))


@router.post("/miembros/{id_miembro}/cese", response_model=ResultadoCese)
def cesar_miembro(
    id_miembro: Id,
    datos: MiembroCese,
    request: Request,
    usuario: Administra,
    conn: Db,
) -> ResultadoCese:
    """Su suplente asume en la misma transacción por lo que resta del período."""
    with _operacion(
        "ORG_MIEMBRO_CESADO", _T_MIEMBRO, usuario, request, conn, str(id_miembro)
    ) as registro:
        _bloquear(conn)
        miembros = _miembros(conn)
        antes = _con_version(miembros, id_miembro, datos.version)
        _exigir_pasada(datos.fecha_cese)
        inicio = antes.desde or antes.eleccion
        if inicio is not None and datos.fecha_cese < inicio:
            raise _fechas("El cese es anterior al inicio del cargo.")
        if datos.causa == "FinPeriodo" and (
            antes.fin is None or datos.fecha_cese < antes.fin
        ):
            raise _fechas("El período aún no termina en esa fecha.")
        cesado = replace(antes, cese=datos.fecha_cese, causa=datos.causa)
        suplente = reglas.suplente_que_asume(cesado, _solo(miembros), datos.fecha_cese)
        asume, avisos = None, []
        if suplente is not None:
            asume = _principalizar(conn, miembros, cesado, suplente, usuario)
        _cesar(conn, antes, datos.fecha_cese, datos.causa, datos.detalle, asume)
        if (
            suplente is None
            and cesado.calidad == "Principal"
            and cesado.desde is not None
            and (cesado.causa != "FinPeriodo" or _queda_periodo(cesado, miembros))
        ):
            avisos.append(reglas.aviso_vacante(cesado))
        guardado, salida = _leer_miembro(conn, id_miembro)
        nuevo, salida_asume = _leer_miembro(conn, asume) if asume else (None, None)
        _confirmar(
            registro,
            conn,
            id_miembro,
            _auditable(guardado) | {"asume": _auditable(nuevo) if nuevo else None},
            _auditable(antes),
        )
        resultado = ResultadoCese(
            cesado=salida,
            asume=salida_asume,
            avisos=_avisos(avisos),
        )
    # Asume aunque tenga un impedimento: se avisa, con la identidad leída ya sin bloqueo
    if asume:
        resultado.avisos += _expediente().avisos_de_impedimento(conn, [asume])
    return resultado


def _queda_periodo(
    cesado: reglas.Miembro, miembros: Mapping[int, tuple[reglas.Miembro, int]]
) -> bool:
    """El temporal cumplió sus días, pero no el período del titular."""
    de = reglas.titular(cesado, {m.id: m for m in _solo(miembros)})
    return (
        reglas.es_temporal(cesado, de)
        and cesado.cese is not None
        and de.fin is not None
        and cesado.cese < de.fin
    )


def _principalizar(
    conn: Connection,
    miembros: Mapping[int, tuple[reglas.Miembro, int]],
    cesado: reglas.Miembro,
    suplente: reglas.Miembro,
    usuario: Usuario,
) -> int:
    """El suplente deja de serlo y abre su fila de principal, con el fin del titular.
    Asume el día del cese o, si se registró después, el de su registro."""
    assert cesado.cese is not None  # nosec B101 - lo fija cesar_miembro
    assert suplente.desde is not None  # nosec B101 - lo exige suplente_que_asume
    desde = max(cesado.cese, suplente.desde)
    id_ = _insertar(
        conn,
        replace(
            suplente,
            calidad="Principal",
            id_principal=None,
            eleccion=None,
            desde=desde,
            registro=None,
            fin=cesado.fin,
            id_origen=cesado.id,
            completa=True,
        ),
        usuario,
    )
    _cesar(conn, suplente, desde, "Otra", "Asume como principal", id_)
    # Los demás suplentes pasan a serlo de quien asumió
    for m in _solo(miembros):
        if m.id_principal == cesado.id and m.cese is None and m.id != suplente.id:
            _actualizar(conn, m.id, IdPrincipal=id_)
    return id_


def _por_anular(
    conn: Connection,
    miembros: Mapping[int, tuple[reglas.Miembro, int]],
    id_: int,
    version: int,
) -> reglas.Miembro:
    if (
        id_ not in miembros
        and conn.execute(
            select(_MIEMBRO.c.IdMiembro).where(
                _de_la_entidad(_MIEMBRO), _MIEMBRO.c.IdMiembro == id_
            )
        ).first()
    ):
        raise _cambiado()  # ya estaba anulado
    m = _miembro(miembros, id_)
    if miembros[id_][1] != version:
        raise _cambiado()
    return m


def _exigir_anulable(
    m: reglas.Miembro,
    otros: Sequence[reglas.Miembro],
    dignidades: Sequence[_Dignidad],
) -> None:
    # Los suplentes de quien asumió vuelven a su titular
    if any(
        o.id_origen == m.id or (o.id_principal == m.id and not m.asumio) for o in otros
    ):
        raise _no_anulable(
            "Otro registro lo tiene como principal o como reemplazado: anule antes ese "
            "registro."
        )
    if any(d.id_miembro == m.id and d.hasta is None for d in dignidades):
        raise _no_anulable(
            "Ocupa un puesto en el consejo: designe antes a otra persona."
        )


def _exigir_reabrible(
    m: reglas.Miembro,
    otros: Sequence[reglas.Miembro],
    dignidades: Sequence[_Dignidad],
) -> None:
    """Al volver a quedar abierto no puede cruzarse con otro cargo suyo, ni con quien
    ocupó después su plaza, ni ser hoy el secretario que no es vocal."""
    assert m.desde is not None  # nosec B101 - solo se cierra a quien ya ejercía
    cruce = _no_anulable(
        "Al reabrir el período anterior se cruzaría con otro registro."
    )
    if any(
        d.id_miembro is None
        and d.hasta is None
        and (d.id_organo, d.id_cliente) == (m.id_organo, m.id_cliente)
        for d in dignidades
    ):
        raise cruce
    por_id = {o.id: o for o in [*otros, m]}
    titular = reglas.titular(m, por_id)
    for o in otros:
        suyo = o.id_cliente == m.id_cliente and _misma_plaza(o, m)
        plaza = (
            o.id_origen is not None
            and reglas.titular(por_id[o.id_origen], por_id) is titular
        )
        if suyo and m.id_cierre is not None and o.id_principal == m.id_cierre:
            raise cruce  # sería suplente de sí mismo
        if (
            o.id != m.id
            and (suyo or plaza)
            and o.desde is not None
            and o.desde != o.cese
            and m.desde < (o.cese or date.max)
        ):
            raise cruce


def _reabrir_puestos(
    conn: Connection,
    cerrados: Sequence[reglas.Miembro],
    dignidades: Sequence[_Dignidad],
) -> list[int]:
    """Los puestos que terminó el cese de `cerrados`, salvo el que ya se dio a otra
    persona."""
    reabiertos: list[int] = []
    ceses = {m.id: m.cese for m in cerrados}
    suyos = [
        d
        for d in dignidades
        if d.id_miembro in ceses and d.hasta == ceses[d.id_miembro]
    ]
    for d in sorted(suyos, key=lambda d: (d.desde, d.id), reverse=True):
        if any(
            o.id != d.id
            and o.id_organo == d.id_organo
            and (o.dignidad == d.dignidad or o.id_cliente == d.id_cliente)
            # Uno recién reabierto ya no termina, aunque durara solo el día del cese
            and (
                o.id in reabiertos
                or (o.desde != o.hasta and d.desde < (o.hasta or date.max))
            )
            for o in dignidades
        ):
            continue
        _actualizar_dignidad(conn, d.id, Hasta=None)
        reabiertos.append(d.id)
    return reabiertos


@router.post("/miembros/{id_miembro}/anulacion", response_model=ResultadoAnulacion)
def anular_miembro(
    id_miembro: Id,
    datos: MiembroAnulacion,
    request: Request,
    usuario: Administra,
    conn: Db,
) -> ResultadoAnulacion:
    """Un registro hecho por error deja de contar, con sus puestos, y vuelve a quedar
    abierto el período que había terminado. Con quien asumió se deshace el cese de su
    titular: él vuelve al cargo y quien asumió, a su suplencia."""
    with _operacion(
        "ORG_MIEMBRO_ANULADO", _T_MIEMBRO, usuario, request, conn, str(id_miembro)
    ) as registro:
        _bloquear(conn)
        miembros = _miembros(conn)
        m = _por_anular(conn, miembros, id_miembro, datos.version)
        otros = [o for o in _solo(miembros) if o.id != m.id]
        dignidades = _dignidades(conn)
        _exigir_anulable(m, otros, dignidades)
        cerrados = [o for o in otros if o.id_cierre == m.id]
        for o in cerrados:
            _exigir_reabrible(o, otros, dignidades)
        _actualizar(
            conn,
            m.id,
            FechaAnulacionUTC=func.sysutcdatetime(),
            MotivoAnulacion=datos.motivo,
            AnuladoPor=exigir_id_interno(usuario.interno()),
        )
        propios = [d.id for d in dignidades if d.id_miembro == m.id]
        for id_ in propios:
            _actualizar_dignidad(conn, id_, FechaAnulacionUTC=func.sysutcdatetime())
        vigentes = [d for d in dignidades if d.id not in propios]
        for o in cerrados:
            _actualizar(
                conn,
                o.id,
                FechaCese=None,
                CausaCese=None,
                DetalleCese=None,
                IdMiembroCierre=None,
            )
        reabiertos = _reabrir_puestos(conn, cerrados, vigentes)
        devueltos = [o.id for o in otros if o.id_principal == m.id]
        for id_ in devueltos:
            _actualizar(conn, id_, IdPrincipal=m.id_origen)
        antes = {v.id for v in reglas.vacantes(_solo(miembros), hoy())}
        vacantes = reglas.vacantes(_solo(_miembros(conn)), hoy())
        _confirmar(
            registro,
            conn,
            m.id,
            {
                "idMiembro": m.id,
                "anulado": True,
                "periodosReabiertos": [o.id for o in cerrados],
                "suplentesDevueltos": devueltos,
                "designacionesAnuladas": propios,
                "designacionesReabiertas": reabiertos,
            },
            _auditable(m),
        )
        resultado = ResultadoAnulacion(
            id_miembro=m.id,
            avisos=_avisos(
                [reglas.aviso_vacante(v) for v in vacantes if v.id not in antes]
            ),
        )
    if cerrados:
        resultado.avisos += _expediente().avisos_de_impedimento(
            conn, [o.id for o in cerrados]
        )
    return resultado


@router.post("/miembros/{id_miembro}/dignidades", response_model=MiembroConAvisos)
def designar_dignidad(
    id_miembro: Id,
    datos: DignidadAlta,
    request: Request,
    usuario: Administra,
    conn: Db,
) -> MiembroConAvisos:
    with _operacion(
        "ORG_DIGNIDAD_DESIGNADA", _T_DIGNIDAD, usuario, request, conn
    ) as registro:
        organos = _bloquear(conn)
        miembros = _miembros(conn)
        m = _miembro(miembros, id_miembro)
        if miembros[id_miembro][1] != datos.version or (m.cese and not m.historico):
            raise _cambiado()
        _exigir_pasada(datos.desde, datos.fecha_capacitacion)
        dignidades = _dignidades(conn)
        if any(
            d.id_miembro == m.id and d.dignidad == datos.dignidad and d.hasta is None
            for d in dignidades
        ):
            raise _ya_vigente("Ya tiene esa dignidad.")
        _exigir_requisitos(conn, organos[m.id_organo], m, datos, dignidades)
        _expediente().exigir_titulo_presidente(conn, m, datos.dignidad)
        nueva = _Dignidad(
            0,
            m.id_organo,
            m.id_cliente,
            m.id,
            datos.dignidad,
            datos.desde,
            m.cese,
            1,
        )
        id_, cerradas = _designar(
            conn,
            dignidades,
            nueva,
            usuario,
            datos.referencia_resolucion,
            datos.fecha_capacitacion,
        )
        _actualizar(conn, m.id)
        _, salida = _leer_miembro(conn, m.id)
        _confirmar(registro, conn, id_, _auditable_dignidad(nueva, id_, cerradas))
        return MiembroConAvisos(miembro=salida, avisos=[])


@router.post("/dignidades/{id_dignidad}/cese", response_model=MiembroConAvisos)
def cesar_dignidad(
    id_dignidad: Id,
    datos: DignidadCese,
    request: Request,
    usuario: Administra,
    conn: Db,
) -> MiembroConAvisos:
    """Solo para el secretario que no es vocal; un vocal la deja con su cese."""
    with _operacion(
        "ORG_DIGNIDAD_CESADA", _T_DIGNIDAD, usuario, request, conn, str(id_dignidad)
    ) as registro:
        _bloquear(conn)
        d = next((x for x in _dignidades(conn) if x.id == id_dignidad), None)
        if d is None:
            raise problema(404, "MIEMBRO_NO_ENCONTRADO", "La designación no existe.")
        if d.id_miembro is not None:
            raise _datos("La dignidad de un vocal termina con su cese.")
        if d.version != datos.version or d.hasta is not None:
            raise _cambiado()
        _exigir_pasada(datos.hasta)
        _cerrar_dignidad(conn, d, datos.hasta)
        cerrada = replace(d, hasta=datos.hasta, version=d.version + 1)
        _confirmar(
            registro,
            conn,
            d.id,
            _auditable_dignidad(cerrada, d.id, []),
            _auditable_dignidad(d, d.id, []),
        )
        return MiembroConAvisos(
            miembro=_salida_secretario(cerrada, _nombres(conn, {d.id_cliente})),
            avisos=[],
        )
