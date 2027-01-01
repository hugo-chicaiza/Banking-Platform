"""GOB-I01 · Expediente de miembros e integrantes: papeles, declaraciones y parentescos.

Las dos puertas de entrada (alta y anotación del registro) las llaman gobierno.py y
comites.py dentro de su transacción, con los órganos y comités ya bloqueados (K-DES-07).
La identidad del personal se lee de SeguridadDB antes de abrirla. La bitácora lleva ids,
clase y resultado: nunca el detalle de una condena, una deuda o un parentesco (K-REG-04).
Las reglas, en expediente_reglas.
"""

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from hashlib import sha256
from hmac import compare_digest
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import Field, ValidationError
from python_multipart.exceptions import MultipartParseError
from sqlalchemy import (
    Connection,
    Date,
    column,
    func,
    insert,
    null,
    or_,
    select,
    table,
    text,
    update,
)
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.schemas import CamelModel
from app.core.api.trazas import trazar
from app.core.documentos import (
    ArchivoMuyGrande,
    ErrorDocumento,
    obtener_servicio,
    problema_documento,
    respuesta_documento,
    respuestas_documento,
)
from app.core.documentos.clamav import AnalisisNoDisponible, analizar_clamav
from app.core.security.auth import Usuario, require_auth, require_roles
from app.core.security.operador import exigir_id_interno
from app.modules.clientes import archivos
from app.modules.creditos import vencimientos_cuotas
from app.modules.organizacion import (
    comites,
    gobierno,
    gobierno_reglas,
    organigrama,
    socios,
)
from app.modules.organizacion import expediente_reglas as reglas
from app.modules.parametros.service import hoy

ORIGEN = "gobierno"
_T_DOCUMENTO = "Organizacion.DocumentoGobierno"
_T_DECLARACION = "Organizacion.DeclaracionGobierno"
_T_PARENTESCO = "Organizacion.ParentescoGobierno"
_DIAS_MORA, _DIAS_MORA_REPRESENTANTE = 60, 90
_CARGOS_DE_CONSEJO = (reglas.VOCAL, reglas.REPRESENTANTE)
_GERENCIA = (reglas.GERENTE, reglas.SUBROGANTE)
_AUDITOR_INTERNO = "AuditorInterno"
# Lo que impide ejercer, frente a lo que solo falta en el expediente
_IMPIDEN = frozenset(
    {
        "IMPEDIMENTO",
        "PERSONAL_COOPERATIVA",
        "MORA_COOPERATIVA",
        "PARENTESCO_PROHIBIDO",
    }
)
# Lo que la cooperativa debe poder comprobar para dar un expediente por completo
_NECESARIAS = frozenset({"PERSONAL_COOPERATIVA", "MORA_COOPERATIVA"})
_AVISO_DE_DUDA = {
    "PERSONAL_COOPERATIVA": "PERSONAL_NO_COMPROBADO",
    "MORA_COOPERATIVA": "MORA_NO_COMPROBADA",
}

Clase = Literal[
    "Titulo",
    "Capacitacion",
    "CertificadoAlDia",
    "DeclaracionJuramentada",
    "Formulario",
    "Ficha",
    "Convocatoria",
    "ActaEleccion",
    "ActaDirectivos",
    "AutorizacionSeps",
    "Otro",
]
Coleccion = Literal["miembros", "integrantes"]
Vinculo = Literal["Consanguinidad", "Afinidad", "Conyuge", "Conviviente"]
Fila = Mapping[Any, Any]
# ("miembros" | "integrantes", id)
Clave = tuple[str, int]


def _de_persona() -> list[Any]:
    return [column("IdMiembro"), column("IdIntegrante")]


def _de_registro() -> list[Any]:
    return [
        column("RegistradoPor"),
        column("Version"),
        column("FechaAnulacionUTC"),
        column("MotivoAnulacion"),
        column("AnuladoPor"),
    ]


_DOCUMENTO = table(
    "DocumentoGobierno",
    column("IdEntidad"),
    column("IdDocumento"),
    *_de_persona(),
    column("Clase"),
    column("ClaveAlmacenamiento"),
    column("NombreOriginal"),
    column("TipoContenido"),
    column("TamanoBytes"),
    column("HashSha256"),
    column("Fecha", Date),
    column("Horas"),
    column("Nivel"),
    column("Afin"),
    *_de_registro(),
    schema="Organizacion",
)
_DECLARACION = table(
    "DeclaracionGobierno",
    column("IdEntidad"),
    column("IdDeclaracion"),
    *_de_persona(),
    column("Fecha", Date),
    column("Motivo"),
    column("RegistradoPor"),
    schema="Organizacion",
)
_IMPEDIMENTO = table(
    "ImpedimentoGobierno",
    column("IdEntidad"),
    column("IdDeclaracion"),
    column("Codigo"),
    column("Declarado"),
    column("FechaHecho", Date),
    column("Gravedad"),
    column("Referencia"),
    schema="Organizacion",
)
_PARENTESCO = table(
    "ParentescoGobierno",
    column("IdEntidad"),
    column("IdParentesco"),
    column("IdMiembroA"),
    column("IdIntegranteA"),
    column("IdMiembroB"),
    column("IdIntegranteB"),
    column("Vinculo"),
    column("Grado"),
    column("ReferenciaAutorizacion"),
    *_de_registro(),
    schema="Organizacion",
)
_RELACION = table(
    "ClienteRelacion",
    column("IdEntidad"),
    column("IdCliente"),
    column("IdClienteRelacionado"),
    column("TipoRelacion"),
    column("GradoParentesco"),
    column("FechaInicio", Date),
    column("FechaFin", Date),
    column("FinalizadoEn"),
    schema="Clientes",
)
_GRADO_INSTALADO = text(
    "SELECT COL_LENGTH(N'Clientes.ClienteRelacion', N'GradoParentesco')"
)
_CREDITO = table(
    "Credito",
    column("IdEntidad"),
    column("IdCredito"),
    column("IdCliente"),
    column("IdSubProducto"),
    column("Estado"),
    schema="Credito",
)
_CUOTA = table(
    "CreditoCuota",
    column("IdEntidad"),
    column("IdCredito"),
    column("Vencimiento", Date),
    column("Estado"),
    column("ReemplazadaDesde"),
    schema="Credito",
)


# --- Modelos ---------------------------------------------------------------------------


class DeclaracionNueva(gobierno.DeclaracionAlta):
    motivo: Literal["Alta", "Semestral", "Sobreviniente"]


class ParentescoAlta(gobierno._Entrada):
    id_miembro: gobierno.Identificador | None = None
    id_integrante: gobierno.Identificador | None = None
    vinculo: Vinculo
    grado: Annotated[int, Field(ge=1, le=10)] | None = None
    referencia_autorizacion: gobierno.Referencia | None = None


class AnulacionExpediente(gobierno._Entrada):
    motivo: gobierno.Motivo
    version: gobierno.Version


class DocumentoAlta(gobierno._Entrada):
    clase: Clase
    fecha: date
    horas: Annotated[int, Field(ge=1, le=2000)] | None = None
    nivel: Literal["Tercer", "Cuarto"] | None = None
    afin: bool | None = None


class Faltante(CamelModel):
    codigo: str
    detalle: str


class DocumentoExpediente(CamelModel):
    id_documento: int
    clase: Clase
    nombre: str
    tamano_bytes: int
    fecha: date
    horas: int | None
    nivel: Literal["Tercer", "Cuarto"] | None
    afin: bool | None
    version: int


class ImpedimentoExpediente(CamelModel):
    codigo: str
    declarado: bool
    fecha_hecho: date | None
    gravedad: Literal["MuyGrave", "Grave", "Leve"] | None
    referencia: str | None


class DeclaracionExpediente(CamelModel):
    fecha: date
    motivo: Literal["Alta", "Semestral", "Sobreviniente"]
    impedimentos: list[ImpedimentoExpediente]


class ParentescoExpediente(CamelModel):
    id_parentesco: int
    persona: str | None
    vinculo: Vinculo
    grado: int | None
    referencia_autorizacion: str | None
    version: int


class ExpedienteGobierno(CamelModel):
    completo: bool
    faltantes: list[Faltante]
    no_comprobado: list[str]
    documentos: list[DocumentoExpediente]
    declaracion: DeclaracionExpediente | None
    parentescos: list[ParentescoExpediente]
    codigos_impedimento: list[str]
    clases_documento: list[Clase]


# --- Datos -----------------------------------------------------------------------------


@dataclass(frozen=True)
class _Conocidos:
    identidades: dict[str, comites._Identidad]
    disponible: bool


def _fichas(conn: Connection, clientes: set[int]) -> set[int]:
    """Todas las fichas de las mismas personas: con la cédula y con el RUC."""
    c = comites._CLIENTE.c
    bases = {
        base
        for lote in gobierno._en_lotes(clientes)
        for f in _filas(
            conn,
            select(c.Identificacion).where(
                gobierno._de_la_entidad(comites._CLIENTE), c.IdCliente.in_(lote)
            ),
        )
        if (base := comites._base(f["Identificacion"]))
    }
    return clientes | {
        f["IdCliente"]
        for lote in gobierno._en_lotes(bases | {f"{b}001" for b in bases})
        for f in _filas(
            conn,
            select(c.IdCliente).where(
                gobierno._de_la_entidad(comites._CLIENTE), c.Identificacion.in_(lote)
            ),
        )
    }


def clientes_a_conocer(
    conn: Connection,
    clientes: set[int],
    miembros: Mapping[int, tuple[gobierno_reglas.Miembro, int]] | None = None,
) -> set[int]:
    """Además de esos: los de los miembros, sus otras fichas y su familia."""
    if miembros is None:
        miembros = gobierno._miembros(conn)
    todos = _fichas(conn, clientes | {m.id_cliente for m in gobierno._solo(miembros)})
    return todos | {
        int(k.partition(":")[2])
        for relacion in _familia(conn, todos, hoy())
        for k in relacion[:2]
    }


def _conocer(
    conn: Connection,
    id_cliente: int | None = None,
    id_usuario: int | None = None,
    miembros: Mapping[int, tuple[gobierno_reglas.Miembro, int]] | None = None,
) -> _Conocidos:
    """Quién es quién entre los miembros, los integrantes y quien entra."""
    integrantes = [i for i, _ in comites._integrantes(conn).values()]
    clientes = comites._ids(integrantes, "cliente")
    usuarios = comites._ids(integrantes, "usuario")
    if id_cliente is not None:
        clientes.add(id_cliente)
    if id_usuario is not None:
        usuarios.add(id_usuario)
    clientes = clientes_a_conocer(conn, clientes, miembros)
    return _Conocidos(*comites._identidades(conn, clientes, usuarios))


Previo = tuple[_Conocidos | None, HTTPException | None]


def ya_identificados(
    conocidos: comites._Conocidos | None, fallo: HTTPException | None
) -> Previo:
    """El alta de un integrante ya leyó la identidad: no se vuelve a pedir."""
    if conocidos is None:
        return None, fallo
    return _Conocidos(conocidos.identidades, True), None


def previo(
    conn: Connection, id_cliente: int | None = None, id_miembro: int | None = None
) -> Previo:
    """Antes de la transacción de una puerta: sin directorio no se registra. El rechazo
    se lanza dentro de la operación, para que quede auditado."""

    def consulta() -> _Conocidos:
        with conn.begin():
            cliente = id_cliente
            if id_miembro is not None:
                fila = gobierno._miembros(conn).get(id_miembro)
                cliente = fila[0].id_cliente if fila else None
            conocidos = _conocer(conn, cliente)
        if not conocidos.disponible:
            raise comites._no_disponible()
        return conocidos

    return comites._previo(consulta)


def _exigir_previo(dado: Previo) -> _Conocidos:
    conocidos, fallo = dado
    if fallo is not None:
        raise fallo
    assert conocidos is not None  # nosec B101 - sin fallo hay identidad
    return conocidos


def _clave(fila: Fila, lado: str = "") -> Clave:
    miembro = fila[f"IdMiembro{lado}"]
    if miembro is not None:
        return ("miembros", miembro)
    return ("integrantes", fila[f"IdIntegrante{lado}"])


def _persona_de(cliente: int | None, usuario: int | None) -> str:
    return f"cliente:{cliente}" if cliente is not None else f"usuario:{usuario}"


@dataclass(frozen=True)
class _Titular:
    """Quien ocupa hoy un cargo que cuenta para el parentesco."""

    clave: Clave
    persona: str
    cargo: str


@dataclass(frozen=True)
class _Sujeto:
    """La fila cuyo expediente se comprueba."""

    clave: Clave
    persona: str
    # Cargo del miembro, o "Control"; None: comité sin parentesco ni papeles
    cargo: str | None
    tipo_comite: str | None = None
    funcion: str | None = None
    organo: Fila | None = None
    # Filas cuyo expediente le cuenta: la suya y las de quien era antes de asumir
    propias: tuple[Clave, ...] = ()
    eleccion: date | None = None
    referencia: date | None = None
    presidente: bool = False
    # Sin registro externo anotado
    pendiente: bool = False
    # Desde cuándo ejerce, si se mira a quien ya está en el cargo
    ejerce_desde: date | None = None
    # Designado por el consejo para cubrir unos días, sin suplente
    provisional: bool = False


@dataclass(frozen=True)
class _Datos:
    hoy: date
    segmento: int | None
    conocidos: _Conocidos
    organos: dict[int, Fila]
    miembros: Mapping[int, Any]
    comites: dict[int, Any]
    integrantes: dict[int, Any]
    # De toda fila, también las anuladas: un parentesco sigue siendo de la persona
    personas: dict[Clave, str]
    documentos: dict[Clave, list[Fila]]
    declaraciones: dict[Clave, list[tuple[Fila, list[Fila]]]]
    parentescos: list[Fila]
    familia: list[tuple[str, str, str, int | None]]
    con_cedula: set[int]
    # cliente -> (vencimiento más antiguo, gracia del producto o None) por producto
    mora: dict[int, list[tuple[date, int | None]]]
    socios: dict[int, date]
    cerrada: bool

    def claves(self, persona: str) -> frozenset[str]:
        identidad = self.conocidos.identidades.get(persona)
        return comites._claves_de(identidad) if identidad else frozenset({persona})


def _por_clave(filas: Iterable[Fila]) -> dict[Clave, list[Fila]]:
    salida: dict[Clave, list[Fila]] = {}
    for f in filas:
        salida.setdefault(_clave(f), []).append(f)
    return salida


def _filas(conn: Connection, consulta: Any) -> list[Any]:
    return list(conn.execute(consulta).mappings().all())


def _vigentes_de(tabla: Any, orden: Any) -> Any:
    return (
        select(tabla)
        .where(gobierno._de_la_entidad(tabla), tabla.c.FechaAnulacionUTC.is_(None))
        .order_by(orden)
    )


def _personas(conn: Connection) -> dict[Clave, str]:
    miembros = gobierno._MIEMBRO
    integrantes = comites._INTEGRANTE
    personas = {
        ("miembros", f["IdMiembro"]): _persona_de(f["IdCliente"], None)
        for f in _filas(
            conn,
            select(miembros.c.IdMiembro, miembros.c.IdCliente).where(
                gobierno._de_la_entidad(miembros)
            ),
        )
    }
    personas |= {
        ("integrantes", f["IdIntegrante"]): _persona_de(f["IdCliente"], f["IdUsuario"])
        for f in _filas(
            conn,
            select(
                integrantes.c.IdIntegrante,
                integrantes.c.IdCliente,
                integrantes.c.IdUsuario,
            ).where(gobierno._de_la_entidad(integrantes)),
        )
    }
    return personas


def _declaraciones(conn: Connection) -> dict[Clave, list[tuple[Fila, list[Fila]]]]:
    detalle: dict[int, list[Fila]] = {}
    for f in _filas(
        conn,
        select(_IMPEDIMENTO)
        .where(gobierno._de_la_entidad(_IMPEDIMENTO))
        .order_by(_IMPEDIMENTO.c.IdDeclaracion, _IMPEDIMENTO.c.Codigo),
    ):
        detalle.setdefault(f["IdDeclaracion"], []).append(f)
    salida: dict[Clave, list[tuple[Fila, list[Fila]]]] = {}
    for f in _filas(
        conn,
        select(_DECLARACION)
        .where(gobierno._de_la_entidad(_DECLARACION))
        .order_by(_DECLARACION.c.IdDeclaracion),
    ):
        salida.setdefault(_clave(f), []).append(
            (f, detalle.get(f["IdDeclaracion"], []))
        )
    return salida


def _familia(
    conn: Connection, clientes: Iterable[int], fecha: date
) -> list[tuple[str, str, str, int | None]]:
    """Cónyuge y parientes anotados en la ficha de cliente de cualquiera de los dos."""
    r = _RELACION.c
    # El grado llega con la migración de Clientes (#957); sin ella solo hay cónyuges
    con_grado = conn.execute(_GRADO_INSTALADO).scalar() is not None
    grado = r.GradoParentesco if con_grado else null().label("GradoParentesco")
    relaciones = {
        (
            f["IdCliente"],
            f["IdClienteRelacionado"],
            f["TipoRelacion"],
            f["GradoParentesco"],
        )
        for lote in gobierno._en_lotes(clientes)
        for f in _filas(
            conn,
            select(r.IdCliente, r.IdClienteRelacionado, r.TipoRelacion, grado).where(
                gobierno._de_la_entidad(_RELACION),
                r.TipoRelacion.in_(("Conyuge", *reglas.GRADOS_PROHIBIDOS)),
                r.FechaInicio <= fecha,
                or_(
                    r.FechaFin.is_(None),
                    r.FechaFin > fecha,
                    (r.FinalizadoEn.is_(None)) & (r.FechaFin == fecha),
                ),
                or_(r.IdCliente.in_(lote), r.IdClienteRelacionado.in_(lote)),
            ),
        )
    }
    return [
        (f"cliente:{a}", f"cliente:{b}", vinculo, g)
        for a, b, vinculo, g in sorted(relaciones, key=str)
    ]


def _mora(
    conn: Connection, clientes: Iterable[int], fecha: date
) -> dict[int, list[tuple[date, int | None]]]:
    """Cuotas impagas de la cooperativa, con los filtros del recálculo de mora y sin
    bloqueo. La gracia es la de cada producto; sin ella confirmada no se afirma nada."""
    c, q = _CREDITO.c, _CUOTA.c
    filas = [
        f
        for lote in gobierno._en_lotes(clientes)
        for f in _filas(
            conn,
            select(
                c.IdCliente,
                c.IdSubProducto,
                func.min(q.Vencimiento).label("Vencimiento"),
            )
            .select_from(_CREDITO.join(_CUOTA, q.IdCredito == c.IdCredito))
            .where(
                gobierno._de_la_entidad(_CREDITO),
                gobierno._de_la_entidad(_CUOTA),
                c.IdCliente.in_(lote),
                c.Estado.in_(("Vigente", "Vencido")),
                q.Estado.notin_(("PAGADA", "CANCELADA")),
                q.ReemplazadaDesde.is_(None),
                q.Vencimiento < fecha - timedelta(days=_DIAS_MORA),
            )
            .group_by(c.IdCliente, c.IdSubProducto),
        )
    ]
    gracias = {
        p: vencimientos_cuotas._gracia_confirmada(conn, int(p), fecha)
        for p in {f["IdSubProducto"] for f in filas}
    }
    salida: dict[int, list[tuple[date, int | None]]] = {}
    for f in filas:
        salida.setdefault(f["IdCliente"], []).append(
            (f["Vencimiento"], gracias[f["IdSubProducto"]])
        )
    return salida


def _cerrada(conn: Connection) -> bool:
    return socios._regla(conn)[0] == "Cerrada"


def _cargar(
    conn: Connection,
    conocidos: _Conocidos,
    miembros: Mapping[int, tuple[gobierno_reglas.Miembro, int]] | None = None,
    organos: Sequence[Mapping[str, Any]] | None = None,
) -> _Datos:
    corte = hoy()
    if miembros is None:
        miembros = gobierno._miembros(conn)
    if organos is None:
        organos = gobierno._filas_organos(conn)
    personas = _personas(conn)
    de_la_persona = set(personas.values()) | set(conocidos.identidades)
    for identidad in conocidos.identidades.values():
        de_la_persona |= comites._claves_de(identidad)
    clientes = sorted(
        int(k.partition(":")[2]) for k in de_la_persona if k.startswith("cliente:")
    )
    cliente = comites._CLIENTE.c
    return _Datos(
        hoy=corte,
        segmento=comites._segmento(conn, corte),
        conocidos=conocidos,
        organos={f["IdOrgano"]: f for f in organos},
        miembros=miembros,
        comites=comites._comites(conn),
        integrantes=comites._integrantes(conn),
        personas=personas,
        documentos=_por_clave(
            _filas(conn, _vigentes_de(_DOCUMENTO, _DOCUMENTO.c.IdDocumento))
        ),
        declaraciones=_declaraciones(conn),
        parentescos=_filas(conn, _vigentes_de(_PARENTESCO, _PARENTESCO.c.IdParentesco)),
        familia=_familia(conn, clientes, corte),
        con_cedula={
            f["IdCliente"]
            for lote in gobierno._en_lotes(clientes)
            for f in _filas(
                conn,
                select(cliente.IdCliente, cliente.Identificacion).where(
                    gobierno._de_la_entidad(comites._CLIENTE),
                    cliente.IdCliente.in_(lote),
                ),
            )
            if comites._base(f["Identificacion"])
        },
        mora=_mora(conn, clientes, corte),
        socios={
            k: v
            for lote in gobierno._en_lotes(clientes)
            for k, v in socios.desde_de(conn, lote).items()
        },
        cerrada=_cerrada(conn),
    )


# --- Sujetos ---------------------------------------------------------------------------


def _anteriores(
    miembros: Mapping[int, tuple[gobierno_reglas.Miembro, int]],
    m: gobierno_reglas.Miembro,
) -> list[Clave]:
    """Las suplencias que se cerraron al asumir: su expediente es de la misma persona."""
    salida: list[Clave] = []
    while m.asumio:
        antes = next(
            (
                o
                for o, _ in miembros.values()
                if o.id_cierre == m.id and o.id_cliente == m.id_cliente
            ),
            None,
        )
        if antes is None:
            break
        salida.append(("miembros", antes.id))
        m = antes
    return salida


def _provisional(datos: _Datos, m: gobierno_reglas.Miembro) -> bool:
    """Vocal que el consejo designa por unos días para una plaza sin suplente."""
    origen = datos.miembros.get(m.id_origen or 0)
    if (
        origen is None
        or origen[0].cese is None
        or m.asumio
        or (m.cargo, m.calidad) != (reglas.VOCAL, "Principal")
    ):
        return False
    if m.desde is None:
        return not m.completa
    por_id = {o.id: o for o in gobierno._solo(datos.miembros)}
    return gobierno_reglas.es_temporal(m, gobierno_reglas.titular(origen[0], por_id))


def _sujeto_miembro(
    datos: _Datos,
    m: gobierno_reglas.Miembro,
    *,
    presidente: bool = False,
    ejerce: bool = False,
) -> _Sujeto:
    anteriores = _anteriores(datos.miembros, m)
    eleccion = m.eleccion or next(
        (
            e
            for _, id_ in anteriores
            if (e := datos.miembros[id_][0].eleccion) is not None
        ),
        None,
    )
    # Los papeles se miran a su registro; de quien asumió, a ese día; si no, a hoy
    registro = m.desde if m.asumio else m.registro
    return _Sujeto(
        clave=("miembros", m.id),
        persona=f"cliente:{m.id_cliente}",
        cargo=m.cargo,
        organo=datos.organos.get(m.id_organo),
        propias=(("miembros", m.id), *anteriores),
        eleccion=eleccion or m.desde or datos.hoy,
        referencia=min(registro or datos.hoy, datos.hoy),
        presidente=presidente,
        pendiente=m.registro is None,
        ejerce_desde=m.desde if ejerce and m.en_cargo(datos.hoy) else None,
        provisional=_provisional(datos, m),
    )


def _sujeto_integrante(
    datos: _Datos, id_: int, persona: str, tipo: str, funcion: str
) -> _Sujeto:
    clave = ("integrantes", id_)
    return _Sujeto(
        clave=clave,
        persona=persona,
        cargo=reglas.CONTROL if tipo == reglas.CONTROL else None,
        tipo_comite=tipo,
        funcion=funcion,
        propias=(clave,),
    )


def _sujeto(datos: _Datos, coleccion: str, id_: int) -> _Sujeto:
    """404 si la fila no existe o está anulada."""
    if coleccion == "miembros":
        m = gobierno._miembro(datos.miembros, id_)
        return _sujeto_miembro(datos, m, ejerce=True)
    fila = datos.integrantes.get(id_)
    if fila is None or fila[0].id_comite not in datos.comites:
        raise problema(404, "INTEGRANTE_NO_ENCONTRADO", "El integrante no existe.")
    integrante = fila[0]
    return _sujeto_integrante(
        datos,
        id_,
        integrante.persona,
        datos.comites[integrante.id_comite][0].tipo,
        integrante.funcion,
    )


def _titulares(datos: _Datos) -> list[_Titular]:
    salida = [
        _Titular(("miembros", m.id), f"cliente:{m.id_cliente}", m.cargo)
        for m, _ in datos.miembros.values()
        if not m.historico and m.en_cargo(datos.hoy)
    ]
    salida += [
        _Titular(("integrantes", i.id), i.persona, reglas.CONTROL)
        for i, _ in datos.integrantes.values()
        if i.id_comite in datos.comites
        and datos.comites[i.id_comite][0].tipo == reglas.CONTROL
        and i.ocupa(datos.hoy)
    ]
    return salida


# --- Comprobaciones --------------------------------------------------------------------


def _declaracion(datos: _Datos, s: _Sujeto) -> tuple[Fila, list[Fila]] | None:
    """La última de sus filas."""
    todas = [d for clave in s.propias for d in datos.declaraciones.get(clave, [])]
    return max(todas, key=lambda d: d[0]["IdDeclaracion"], default=None)


def _papeles(datos: _Datos, s: _Sujeto) -> list[reglas.Papel]:
    return [
        reglas.Papel(f["Clase"], f["Fecha"], f["Horas"], f["Afin"])
        for clave in s.propias
        for f in datos.documentos.get(clave, [])
    ]


def _respuesta(f: Fila) -> reglas.Respuesta:
    return reglas.Respuesta(
        f["Codigo"], bool(f["Declarado"]), f["FechaHecho"], f["Gravedad"]
    )


def _respuestas_de_la_persona(
    datos: _Datos, s: _Sujeto, nuevas: Iterable[reglas.Respuesta] = ()
) -> list[reglas.Respuesta]:
    """De sus filas no anuladas, por cada pregunta que aplica al cargo: todos los "Sí"
    de un hecho con plazo y, de una condición actual, la última respuesta."""
    mias = datos.claves(s.persona)
    en_pie = {"miembros": datos.miembros, "integrantes": datos.integrantes}
    filas = set(s.propias) | {
        (coleccion, id_)
        for (coleccion, id_), p in datos.personas.items()
        if p in mias and id_ in en_pie[coleccion]
    }
    guardadas = [
        _respuesta(f)
        for _, respuestas in sorted(
            (d for k in filas for d in datos.declaraciones.get(k, [])),
            key=lambda d: d[0]["IdDeclaracion"],
        )
        for f in respuestas
    ]
    hechos: list[reglas.Respuesta] = []
    condiciones: dict[str, reglas.Respuesta] = {}
    for r in [*guardadas, *nuevas]:
        if not reglas.con_plazo(r.codigo):
            condiciones[r.codigo] = r
        elif r.declarado:
            hechos.append(r)
    aplican = reglas.codigos(s.cargo, s.tipo_comite)
    return [r for r in (*hechos, *condiciones.values()) if r.codigo in aplican]


def _sobrevenido(s: _Sujeto, r: reglas.Respuesta) -> bool:
    """Un litigio posterior no marca al vocal que ya ejerce."""
    return (
        r.codigo == "Litigio"
        and s.cargo == reglas.VOCAL
        and s.ejerce_desde is not None
        and r.hecho is not None
        and r.hecho > s.ejerce_desde
    )


def _declarados(
    datos: _Datos, s: _Sujeto, nuevas: Iterable[reglas.Respuesta] = ()
) -> tuple[list[tuple[str, str]], bool]:
    """(lo declarado que impide, declaró un pariente directivo que hay que anotar)."""
    impide: list[tuple[str, str]] = []
    pariente = False
    for r in _respuestas_de_la_persona(datos, s, nuevas):
        # Fuera de control no impide por sí solo: deciden las reglas de parentesco
        if r.codigo == reglas.PARIENTE_DIRECTIVO and s.tipo_comite != reglas.CONTROL:
            pariente |= r.declarado
        elif reglas.impide(r, datos.hoy, s.eleccion) and not _sobrevenido(s, r):
            impide.append(("IMPEDIMENTO", reglas.NOMBRES[r.codigo]))
    return list(dict.fromkeys(impide)), pariente


def _sin_anotar(datos: _Datos, s: _Sujeto) -> bool:
    """Falta anotar un parentesco en grado prohibido con quien hoy ocupa un cargo."""
    mias = datos.claves(s.persona)
    con_cargo = {t.persona for t in _titulares(datos)} - mias
    for p in datos.parentescos:
        if not reglas.parentesco_cercano(p["Vinculo"], p["Grado"]):
            continue
        a, b = (datos.personas.get(_clave(p, lado), "") for lado in "AB")
        if any(
            suyo in mias and datos.claves(otro) & con_cargo
            for suyo, otro in ((a, b), (b, a))
        ):
            return False
    return True


_REGISTRAR_PARENTESCO = ("PARENTESCO_SIN_REGISTRAR", "registrar el parentesco")


def _ejercidos(datos: _Datos, s: _Sujeto, excluir: Iterable[Clave]) -> set[str]:
    """Cargos de consejo, de gerencia y de auditor interno que la persona ejerce hoy."""
    mias, fuera = datos.claves(s.persona), set(excluir) | set(s.propias)
    cargos = {
        m.cargo
        for m, _ in datos.miembros.values()
        if f"cliente:{m.id_cliente}" in mias
        and not m.historico
        and m.en_cargo(datos.hoy)
        and ("miembros", m.id) not in fuera
    }
    if any(
        i.funcion == _AUDITOR_INTERNO
        and i.persona in mias
        and i.id_comite in datos.comites
        and i.ocupa(datos.hoy)
        and ("integrantes", i.id) not in fuera
        for i, _ in datos.integrantes.values()
    ):
        cargos.add(_AUDITOR_INTERNO)
    return cargos


def _incompatibles(
    datos: _Datos, s: _Sujeto, excluir: Iterable[Clave]
) -> list[tuple[str, str]]:
    """Gerente, subrogante o auditor interno no es a la vez vocal ni representante."""
    ejercidos = _ejercidos(datos, s, excluir)
    empleado = {*_GERENCIA, _AUDITOR_INTERNO}
    if s.cargo in _CARGOS_DE_CONSEJO and ejercidos & empleado:
        return [
            (
                "PERSONAL_COOPERATIVA",
                "es gerente, gerente subrogante o auditor interno en funciones",
            )
        ]
    if (s.cargo in _GERENCIA or s.funcion == _AUDITOR_INTERNO) and ejercidos & set(
        _CARGOS_DE_CONSEJO
    ):
        return [("IMPEDIMENTO", "ejerce de vocal o representante")]
    return []


def _mora_propia(datos: _Datos, s: _Sujeto) -> tuple[list[tuple[str, str]], list[str]]:
    if s.cargo not in (*_CARGOS_DE_CONSEJO, *_GERENCIA):
        return [], []
    limite = _DIAS_MORA_REPRESENTANTE if s.cargo == reglas.REPRESENTANTE else _DIAS_MORA
    cuotas = [
        cuota
        for k in datos.claves(s.persona)
        if k.startswith("cliente:")
        for cuota in datos.mora.get(int(k.partition(":")[2]), [])
    ]
    if any(
        gracia is not None
        and vencimientos_cuotas.dias_mora(datos.hoy, vencimiento, gracia) > limite
        for vencimiento, gracia in cuotas
    ):
        detalle = f"mora mayor a {limite} días con la cooperativa"
        return [("MORA_COOPERATIVA", detalle)], []
    sin_gracia = any(
        gracia is None and (datos.hoy - vencimiento).days > limite
        for vencimiento, gracia in cuotas
    )
    return [], ["MORA_COOPERATIVA"] if sin_gracia else []


def _conyuge_vetado(datos: _Datos, s: _Sujeto) -> list[tuple[str, str]]:
    """Elecciones no admite al cónyuge de un directivo ni de alguien del personal."""
    if s.tipo_comite != reglas.ELECCIONES:
        return []
    mias = datos.claves(s.persona)
    pares = [(a, b) for a, b, v, _ in datos.familia if v in reglas.SIN_GRADO] + [
        (
            datos.personas.get(_clave(p, "A"), ""),
            datos.personas.get(_clave(p, "B"), ""),
        )
        for p in datos.parentescos
        if p["Vinculo"] in reglas.SIN_GRADO
    ]
    conyuges: set[str] = set()
    for a, b in pares:
        for suyo, otro in ((a, b), (b, a)):
            if suyo in mias:
                conyuges |= datos.claves(otro)
    conyuges -= mias
    personal = any(
        (identidad := datos.conocidos.identidades.get(k)) is not None
        and identidad.sin_baja
        for k in conyuges
    )
    directivo = any(
        t.persona in conyuges and t.cargo in (reglas.VOCAL, *_GERENCIA)
        for t in _titulares(datos)
    )
    if not (personal or directivo):
        return []
    return [
        (
            "PARENTESCO_PROHIBIDO",
            "es cónyuge o conviviente de un directivo o de personal de la cooperativa",
        )
    ]


def _datos_propios(
    datos: _Datos, s: _Sujeto, excluir: Iterable[Clave] = ()
) -> tuple[list[tuple[str, str]], list[str]]:
    """Lo que la cooperativa sabe por sí misma: (impide, no se pudo comprobar)."""
    impide: list[tuple[str, str]] = []
    dudas: list[str] = []
    if s.cargo in _CARGOS_DE_CONSEJO:
        cliente = int(s.persona.partition(":")[2])
        identidad = datos.conocidos.identidades.get(s.persona)
        if identidad is not None and identidad.sin_baja:
            impide.append(("PERSONAL_COOPERATIVA", "es personal de la cooperativa"))
        elif not datos.conocidos.disponible or cliente not in datos.con_cedula:
            dudas.append("PERSONAL_COOPERATIVA")
    incompatibles = _incompatibles(datos, s, excluir)
    if not any(codigo == "PERSONAL_COOPERATIVA" for codigo, _ in impide):
        impide += incompatibles
    mora, sin_comprobar = _mora_propia(datos, s)
    return (
        impide + mora + _conyuge_vetado(datos, s),
        dudas + sin_comprobar,
    )


def _parientes(
    datos: _Datos, s: _Sujeto, excluir: Iterable[Clave] = ()
) -> tuple[bool, bool]:
    """(parentesco no admitido, falta la autorización de uno que sí la admite)."""
    if s.cargo is None:
        return False, False
    mias = datos.claves(s.persona)
    # (la otra persona, vínculo, grado, autorización)
    vinculos: list[tuple[frozenset[str], str, int | None, str | None]] = []
    for p in datos.parentescos:
        a, b = (datos.personas.get(_clave(p, lado), "") for lado in ("A", "B"))
        for suyo, otro in ((a, b), (b, a)):
            if suyo in mias:
                vinculos.append(
                    (
                        datos.claves(otro),
                        p["Vinculo"],
                        p["Grado"],
                        p["ReferenciaAutorizacion"],
                    )
                )
    for a, b, vinculo, grado in datos.familia:
        for suyo, otro in ((a, b), (b, a)):
            if suyo in mias:
                vinculos.append((datos.claves(otro), vinculo, grado, None))
    prohibido = falta = False
    fuera = set(excluir) | set(s.propias)
    for t in _titulares(datos):
        if t.clave in fuera or t.persona in mias:
            continue
        suyas = datos.claves(t.persona)
        cercanos = [
            v for v in vinculos if v[0] & suyas and reglas.parentesco_cercano(*v[1:3])
        ]
        if not cercanos or not reglas.parentesco_alcanza(
            s.cargo, t.cargo, datos.segmento
        ):
            continue
        if not reglas.admite_autorizacion(s.cargo, t.cargo):
            prohibido = True
        elif not any(v[3] for v in cercanos):
            falta = True
    return prohibido, falta


def _titulado(datos: _Datos, s: _Sujeto) -> bool:
    """Para el mínimo del consejo: de un área afín, salvo en una cooperativa cerrada."""
    return reglas.tiene_titulo(_papeles(datos, s), afin=not datos.cerrada)


def _titulos_y_antiguedad(datos: _Datos, s: _Sujeto) -> list[tuple[str, str]]:
    salida = []
    if s.cargo == reglas.VOCAL and s.organo is not None:
        anios = reglas.antiguedad_exigida(s.organo["AntiguedadMinimaAnios"])
        socio = datos.socios.get(int(s.persona.partition(":")[2]))
        if not reglas.con_antiguedad(socio, s.eleccion or datos.hoy, anios):
            salida.append(
                (
                    "ANTIGUEDAD_INSUFICIENTE",
                    f"{anios} años como cliente antes de la elección",
                )
            )
    if (
        s.presidente
        and datos.segmento in reglas.SEGMENTOS_CON_CALIFICACION
        and not reglas.tiene_titulo(_papeles(datos, s), afin=True)
    ):
        salida.append(("TITULO_AFIN", "título en un área afín"))
    return salida


def _faltantes_de_papeles(datos: _Datos, s: _Sujeto) -> list[tuple[str, str]]:
    return [
        *_titulos_y_antiguedad(datos, s),
        *reglas.papeles_faltantes(
            s.cargo or "",
            datos.segmento,
            _papeles(datos, s),
            s.referencia or datos.hoy,
            s.provisional,
        ),
    ]


def _sin_declaracion(datos: _Datos, s: _Sujeto) -> list[tuple[str, str]]:
    """Para registrar hace falta una declaración de seis meses como mucho."""
    declaracion = _declaracion(datos, s)
    if declaracion is None:
        return [("DECLARACION_PENDIENTE", "declaración de impedimentos")]
    if s.pendiente and not reglas.declaracion_vigente(
        declaracion[0]["Fecha"], datos.hoy
    ):
        detalle = "declaración de impedimentos de los últimos 6 meses"
        return [("DECLARACION_VENCIDA", detalle)]
    return []


def _evaluar(datos: _Datos, s: _Sujeto) -> tuple[list[tuple[str, str]], list[str]]:
    """(faltantes, no comprobado) de una fila ya guardada."""
    impide, pariente = _declarados(datos, s)
    propios, dudas = _datos_propios(datos, s)
    faltan = [*_sin_declaracion(datos, s), *impide, *propios]
    if any(_parientes(datos, s)):
        faltan.append(
            ("PARENTESCO_PROHIBIDO", "parentesco no admitido con quien ocupa un cargo")
        )
    if pariente and _sin_anotar(datos, s):
        faltan.append(_REGISTRAR_PARENTESCO)
    faltan += _faltantes_de_papeles(datos, s)
    if s.cargo in _CARGOS_DE_CONSEJO and datos.segmento is None:
        dudas.append("SEGMENTO_NO_REGISTRADO")
    return faltan, dudas


def _completo(faltan: Sequence[tuple[str, str]], dudas: Sequence[str]) -> bool:
    return not faltan and not _NECESARIAS & set(dudas)


def _avisos_de_quien_ejerce(
    faltan: Sequence[tuple[str, str]], dudas: Sequence[str]
) -> list[str]:
    """El impedimento se avisa aparte y sin decir cuál."""
    codigos = {codigo for codigo, _ in faltan}
    salida = ["IMPEDIMENTO_SOBREVINIENTE"] if codigos & _IMPIDEN else []
    if not _completo(faltan, dudas) and (codigos - _IMPIDEN or not codigos):
        salida.append("EXPEDIENTE_INCOMPLETO")
    return salida


# --- Puertas ---------------------------------------------------------------------------


def _no_admitido(codigo: str, mensaje: str) -> Exception:
    """A quien pide se le dice cuál; la bitácora solo que no se admitió."""
    error = problema(409, codigo, mensaje)
    error.__dict__["codigo_auditado"] = "EXPEDIENTE_NO_ADMITIDO"
    return error


def _parentesco_prohibido() -> Exception:
    return _no_admitido(
        "PARENTESCO_PROHIBIDO",
        "No puede registrarse: tiene un parentesco no admitido con quien ocupa un cargo.",
    )


def _exigir_sin_impedimentos(motivos: Sequence[tuple[str, str]]) -> None:
    if any(codigo == "PARENTESCO_PROHIBIDO" for codigo, _ in motivos):
        raise _parentesco_prohibido()
    if motivos:
        detalle = "; ".join(d for _, d in motivos)
        raise _no_admitido("IMPEDIMENTO", f"No puede registrarse: {detalle}.")


def _incompleto(faltan: Sequence[tuple[str, str]], en_alta: bool) -> Exception:
    mensaje = f"Expediente incompleto. Falta: {'; '.join(d for _, d in faltan)}."
    if en_alta:
        mensaje += " Guarde sin fecha de registro y adjunte los papeles."
    return problema(409, "EXPEDIENTE_INCOMPLETO", mensaje)


def validar_declaracion(
    declaracion: "gobierno.DeclaracionAlta",
    cargo: str | None = None,
    tipo_comite: str | None = None,
) -> list[reglas.Respuesta]:
    respuestas = [
        reglas.Respuesta(r.codigo, r.declarado, r.fecha_hecho, r.gravedad)
        for r in declaracion.impedimentos
    ]
    motivo = reglas.validar_respuestas(
        respuestas, reglas.codigos(cargo, tipo_comite), hoy()
    )
    if motivo:
        raise gobierno._datos(motivo)
    return respuestas


def _avisos_de_alta(
    declaracion: object, dudas: Sequence[str], pendientes: Sequence[str] = ()
) -> list[str]:
    avisos = [] if declaracion is not None else ["DECLARACION_PENDIENTE"]
    return [*avisos, *pendientes, *(_AVISO_DE_DUDA.get(d, d) for d in dudas)]


def exigir_alta_miembro(
    conn: Connection,
    dado: Previo,
    nuevo: gobierno_reglas.Miembro,
    declaracion: "gobierno.DeclaracionAlta | None",
    cerrados: Sequence[gobierno_reglas.Miembro],
) -> list[str]:
    """Primera puerta; con fecha de registro, también la segunda. Devuelve avisos."""
    respuestas = (
        validar_declaracion(declaracion, cargo=nuevo.cargo) if declaracion else []
    )
    datos = _cargar(conn, _exigir_previo(dado))
    s = _sujeto_miembro(datos, nuevo)
    excluir = [("miembros", m.id) for m in cerrados]
    impide, pariente = _declarados(datos, s, respuestas)
    propios, dudas = _datos_propios(datos, s, excluir)
    _exigir_sin_impedimentos([*impide, *propios])
    prohibido, falta = _parientes(datos, s, excluir)
    # Sin registro se guarda como pendiente: la autorización se anota antes de registrar
    if prohibido or (falta and nuevo.desde is not None):
        raise _parentesco_prohibido()
    pariente = pariente and _sin_anotar(datos, s)
    if nuevo.desde is not None:
        faltan = _faltantes_de_papeles(datos, s)
        if pariente:
            faltan.insert(0, _REGISTRAR_PARENTESCO)
        if declaracion is None:
            faltan.insert(0, ("DECLARACION_PENDIENTE", "declaración de impedimentos"))
        if faltan:
            raise _incompleto(faltan, en_alta=True)
    if s.cargo in _CARGOS_DE_CONSEJO and datos.segmento is None:
        dudas.append("SEGMENTO_NO_REGISTRADO")
    pendientes = ["PARENTESCO_SIN_AUTORIZACION"] if falta else []
    if pariente:
        pendientes.append("PARENTESCO_SIN_REGISTRAR")
    return _avisos_de_alta(declaracion, dudas, pendientes)


def _puestos(
    datos: _Datos,
    organo: int,
    calidad: str,
    excluir: Iterable[Clave] = (),
    *,
    en_periodo: bool = False,
) -> dict[int, bool]:
    """Puesto de vocal de esa calidad -> si quien lo tiene (o alguno de los suplentes de
    ese principal) tiene título."""
    fuera = set(excluir)
    puestos: dict[int, bool] = {}
    for m, _ in datos.miembros.values():
        if (
            m.id_organo != organo
            or m.cargo != reglas.VOCAL
            or m.calidad != calidad
            or m.historico
            or not m.en_cargo(datos.hoy)
            or ("miembros", m.id) in fuera
            or (en_periodo and m.fin is not None and m.fin < datos.hoy)
        ):
            continue
        puesto = m.id_principal or m.id
        puestos[puesto] = puestos.get(puesto, False) or _titulado(
            datos, _sujeto_miembro(datos, m)
        )
    return puestos


def _exigir_titulados(
    datos: _Datos,
    s: _Sujeto,
    nuevo: gobierno_reglas.Miembro,
    cerrados: Sequence[gobierno_reglas.Miembro],
) -> None:
    if s.organo is None or _titulado(datos, s):
        return
    principales = s.organo["PrincipalesEstatuto"]
    minimo = reglas.titulados_minimos(principales, datos.segmento)
    puestos = _puestos(
        datos,
        nuevo.id_organo,
        nuevo.calidad,
        [s.clave, *(("miembros", m.id) for m in cerrados)],
        en_periodo=True,
    )
    if not minimo or puestos.setdefault(nuevo.id_principal or nuevo.id, False):
        return
    sin = sum(not titulado for titulado in puestos.values())
    if reglas.titulados_imposibles(principales, minimo, sin):
        calidad = "principales" if nuevo.calidad == "Principal" else "suplentes"
        raise problema(
            409,
            "TITULADOS_INSUFICIENTES",
            "Con este registro el consejo ya no podría reunir el mínimo de "
            f"{minimo} vocales {calidad} con título.",
        )


def exigir_registro(
    conn: Connection,
    dado: Previo,
    nuevo: gobierno_reglas.Miembro,
    cerrados: Sequence[gobierno_reglas.Miembro],
    *,
    ya_ejerce: bool,
) -> list[str]:
    """Segunda puerta: la anotación del registro. Devuelve lo que no se pudo comprobar."""
    datos = _cargar(conn, _exigir_previo(dado))
    s = _sujeto_miembro(datos, nuevo, ejerce=ya_ejerce)
    # `nuevo` ya trae la fecha que se anota, pero todavía no la tiene guardada
    s = replace(s, pendiente=True)
    excluir = [("miembros", m.id) for m in cerrados]
    impide, pariente = _declarados(datos, s)
    propios, dudas = _datos_propios(datos, s, excluir)
    _exigir_sin_impedimentos([*impide, *propios])
    if any(_parientes(datos, s, excluir)):
        raise _parentesco_prohibido()
    if nuevo.cargo == reglas.VOCAL and not ya_ejerce:
        _exigir_titulados(datos, s, nuevo, cerrados)
    faltan = _faltantes_de_papeles(datos, s)
    if pariente and _sin_anotar(datos, s):
        faltan.insert(0, _REGISTRAR_PARENTESCO)
    faltan = [*_sin_declaracion(datos, s), *faltan]
    if faltan:
        raise _incompleto(faltan, en_alta=False)
    return [_AVISO_DE_DUDA[d] for d in dudas if d in _NECESARIAS]


def exigir_titulo_presidente(
    conn: Connection, m: gobierno_reglas.Miembro, dignidad: str
) -> None:
    """Quien preside un consejo en los segmentos 1 a 3 tiene título afín."""
    if (
        dignidad != "Presidente"
        or m.historico
        or comites._segmento(conn, hoy()) not in reglas.SEGMENTOS_CON_CALIFICACION
    ):
        return
    propias = [("miembros", m.id), *_anteriores(gobierno._miembros(conn), m)]
    documentos = _por_clave(
        _filas(conn, _vigentes_de(_DOCUMENTO, _DOCUMENTO.c.IdDocumento))
    )
    if not any(
        f["Clase"] == "Titulo" and f["Afin"]
        for clave in propias
        for f in documentos.get(clave, [])
    ):
        raise problema(
            409,
            "REQUISITO_DIGNIDAD",
            "Requiere un título en un área afín cargado en su expediente.",
        )


def exigir_alta_integrante(
    conn: Connection,
    dado: Previo,
    nuevo: "comites.reglas.Integrante",
    tipo: str,
    declaracion: "gobierno.DeclaracionAlta | None",
    cerrados: Iterable[int],
) -> list[str]:
    respuestas = (
        validar_declaracion(declaracion, tipo_comite=tipo) if declaracion else []
    )
    datos = _cargar(conn, _exigir_previo(dado))
    s = _sujeto_integrante(datos, 0, nuevo.persona, tipo, nuevo.funcion)
    excluir = [("integrantes", i) for i in cerrados]
    impide, _ = _declarados(datos, s, respuestas)
    propios, dudas = _datos_propios(datos, s, excluir)
    _exigir_sin_impedimentos([*impide, *propios])
    if any(_parientes(datos, s, excluir)):
        raise _parentesco_prohibido()
    return _avisos_de_alta(declaracion, dudas)


def guardar_declaracion(
    conn: Connection,
    coleccion: str,
    id_: int,
    declaracion: "gobierno.DeclaracionAlta",
    motivo: str,
    usuario: Usuario,
) -> int:
    id_declaracion = conn.execute(
        insert(_DECLARACION)
        .values(
            **_de_fila(coleccion, id_),
            Fecha=hoy(),
            Motivo=motivo,
            RegistradoPor=exigir_id_interno(usuario.interno()),
        )
        .returning(_DECLARACION.c.IdDeclaracion)
    ).scalar_one()
    conn.execute(
        insert(_IMPEDIMENTO),
        [
            {
                "IdDeclaracion": id_declaracion,
                "Codigo": r.codigo,
                "Declarado": r.declarado,
                "FechaHecho": r.fecha_hecho,
                "Gravedad": r.gravedad,
                "Referencia": r.referencia,
            }
            for r in declaracion.impedimentos
        ],
    )
    return id_declaracion


def _de_fila(coleccion: str, id_: int, lado: str = "") -> dict[str, int]:
    columna = "IdMiembro" if coleccion == "miembros" else "IdIntegrante"
    return {f"{columna}{lado}": id_}


# --- Consultas de gobierno y comités ---------------------------------------------------


def _avisos_de_titulados(datos: _Datos) -> list[tuple[int, dict[str, Any]]]:
    salida = []
    for id_, organo in datos.organos.items():
        if organo["Estado"] != "A" or organo["Tipo"] not in gobierno_reglas.CONSEJOS:
            continue
        minimo = reglas.titulados_minimos(organo["PrincipalesEstatuto"], datos.segmento)
        for calidad in ("Principal", "Suplente"):
            puestos = _puestos(datos, id_, calidad)
            actual = sum(puestos.values())
            if puestos and actual < minimo:
                salida.append(
                    (id_, {"calidad": calidad, "actual": actual, "minimo": minimo})
                )
    return salida


def resumen_gobierno(
    conn: Connection,
    visibles: Iterable[int],
    miembros: Mapping[int, tuple[gobierno_reglas.Miembro, int]],
    organos: Sequence[Mapping[str, Any]],
    dignidades: Iterable["gobierno._Dignidad"],
) -> tuple[dict[int, bool], list["gobierno.AvisoGobierno"]]:
    """Si cada miembro tiene el expediente completo, y lo que falta en general.

    Recibe lo que la consulta ya leyó: releerlo podría traer otra foto.
    """
    datos = _cargar(conn, _conocer(conn, miembros=miembros), miembros, organos)
    presidentes = {
        d.id_miembro
        for d in dignidades
        if d.dignidad == "Presidente" and d.rige(datos.hoy)
    }
    completos: dict[int, bool] = {}
    avisos: list[gobierno.AvisoGobierno] = []

    def aviso(codigo: str, organo: int | None, miembro: int | None, **otros) -> None:
        avisos.append(
            gobierno.AvisoGobierno(
                codigo=codigo, id_organo=organo, id_miembro=miembro, parametros=otros
            )
        )

    for id_ in visibles:
        m = datos.miembros[id_][0]
        if m.historico:
            continue
        s = _sujeto_miembro(datos, m, presidente=id_ in presidentes, ejerce=True)
        faltan, dudas = _evaluar(datos, s)
        completos[id_] = _completo(faltan, dudas)
        if m.en_cargo(datos.hoy):
            for codigo in _avisos_de_quien_ejerce(faltan, dudas):
                aviso(codigo, m.id_organo, id_)
    for organo, parametros in _avisos_de_titulados(datos):
        aviso("TITULADOS_INSUFICIENTES", organo, None, **parametros)
    if datos.segmento is None and any(
        datos.miembros[i][0].cargo in _CARGOS_DE_CONSEJO for i in completos
    ):
        aviso("SEGMENTO_NO_REGISTRADO", None, None)
    return completos, avisos


def resumen_comites(
    conn: Connection, visibles: Iterable[int]
) -> tuple[dict[int, bool], list[tuple[str, int]]]:
    datos = _cargar(conn, _conocer(conn))
    completos: dict[int, bool] = {}
    avisos: list[tuple[str, int]] = []
    for id_ in visibles:
        faltan, dudas = _evaluar(datos, _sujeto(datos, "integrantes", id_))
        completos[id_] = _completo(faltan, dudas)
        avisos += [(c, id_) for c in _avisos_de_quien_ejerce(faltan, dudas)]
    return completos, avisos


def avisos_de_impedimento(
    conn: Connection, ids: Iterable[int]
) -> list["gobierno.AvisoGobierno"]:
    """De quien asume o vuelve a un cargo: no se le impide, se avisa. El cambio ya está
    guardado: si esto falla no se devuelve un error, se dice que no se comprobó."""
    ids = list(ids)

    def aviso(codigo: str, organo: int | None, id_: int) -> "gobierno.AvisoGobierno":
        return gobierno.AvisoGobierno(
            codigo=codigo, id_organo=organo, id_miembro=id_, parametros={}
        )

    try:
        datos = _cargar(conn, _conocer(conn))
        if datos.conocidos.disponible:
            salida = []
            for id_ in ids:
                fila = datos.miembros.get(id_)
                if fila is None or fila[0].historico or not fila[0].en_cargo(datos.hoy):
                    continue
                s = _sujeto_miembro(datos, fila[0], ejerce=True)
                if _IMPIDEN & {codigo for codigo, _ in _evaluar(datos, s)[0]}:
                    organo = fila[0].id_organo
                    salida.append(aviso("IMPEDIMENTO_SOBREVINIENTE", organo, id_))
            return salida
    except Exception as error:  # noqa: BLE001 - nada de aquí deshace lo confirmado
        logger.warning("impedimentos sin comprobar tipo=%s", type(error).__name__)
    return [aviso("IMPEDIMENTO_NO_COMPROBADO", None, id_) for id_ in ids]


# --- Respuestas ------------------------------------------------------------------------


def _nombres(conn: Connection, personas: set[str]) -> dict[str, str]:
    """Solo el nombre (K-DAT-06). Sin directorio, el personal va sin él."""
    ids = {
        clase: {int(p.partition(":")[2]) for p in personas if p.startswith(clase)}
        for clase in ("cliente", "usuario")
    }
    nombres = {
        f"cliente:{i}": n for i, n in gobierno._nombres(conn, ids["cliente"]).items()
    }
    if ids["usuario"]:
        try:
            with comites._directorio() as directorio:
                for lote in gobierno._en_lotes(ids["usuario"]):
                    personal = organigrama.nombres_de(directorio, set(lote), set())
                    nombres |= {f"usuario:{i}": n for i, n in personal.usuarios.items()}
        except SQLAlchemyError as error:
            comites._sin_directorio(error)
    return nombres


def _expediente(conn: Connection, coleccion: str, id_: int) -> ExpedienteGobierno:
    datos = _cargar(conn, _conocer(conn))
    s = _sujeto(datos, coleccion, id_)
    if coleccion == "miembros" and any(
        d.id_miembro == id_ and d.dignidad == "Presidente" and d.rige(datos.hoy)
        for d in gobierno._dignidades(conn)
    ):
        s = replace(s, presidente=True)
    faltan, dudas = _evaluar(datos, s)
    declaracion = _declaracion(datos, s)
    mias = datos.claves(s.persona)
    parientes = [
        (p, otro)
        for p in datos.parentescos
        for a, b in [tuple(datos.personas[_clave(p, lado)] for lado in "AB")]
        for suyo, otro in ((a, b), (b, a))
        if suyo in mias
    ]
    nombres = _nombres(conn, {otro for _, otro in parientes})
    return ExpedienteGobierno(
        completo=_completo(faltan, dudas),
        faltantes=[Faltante(codigo=c, detalle=d) for c, d in faltan],
        no_comprobado=dudas,
        documentos=[
            DocumentoExpediente(
                id_documento=f["IdDocumento"],
                clase=f["Clase"],
                nombre=f["NombreOriginal"],
                tamano_bytes=f["TamanoBytes"],
                fecha=f["Fecha"],
                horas=f["Horas"],
                nivel=f["Nivel"],
                afin=f["Afin"],
                version=f["Version"],
            )
            for clave in s.propias
            for f in datos.documentos.get(clave, [])
        ],
        declaracion=None
        if declaracion is None
        else DeclaracionExpediente(
            fecha=declaracion[0]["Fecha"],
            motivo=declaracion[0]["Motivo"],
            impedimentos=[
                ImpedimentoExpediente(
                    codigo=f["Codigo"],
                    declarado=f["Declarado"],
                    fecha_hecho=f["FechaHecho"],
                    gravedad=f["Gravedad"],
                    referencia=f["Referencia"],
                )
                for f in declaracion[1]
            ],
        ),
        parentescos=[
            ParentescoExpediente(
                id_parentesco=p["IdParentesco"],
                persona=nombres.get(otro),
                vinculo=p["Vinculo"],
                grado=p["Grado"],
                referencia_autorizacion=p["ReferenciaAutorizacion"],
                version=p["Version"],
            )
            for p, otro in parientes
        ],
        codigos_impedimento=reglas.codigos(s.cargo, s.tipo_comite),
        clases_documento=list(reglas.NOMBRES_CLASE),  # type: ignore[arg-type]
    )


# --- Rutas -----------------------------------------------------------------------------


def _id_de_la_traza(request: Request) -> str | None:
    """Tipo e id de la persona consultada; en lo demás, el primer id de la ruta."""
    p = request.path_params
    if "id_persona" in p:
        return f"{p['tipo']}:{p['id_persona']}"[:64]
    return next((str(v)[:64] for v in p.values()), None)


def _sin_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/organizacion/gobierno",
    tags=["organizacion"],
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_auth),
        trazar("ORG_EXPEDIENTE", _T_DOCUMENTO, auditar=True, id_de=_id_de_la_traza),
        Depends(_sin_cache),
    ],
)
Lee = Annotated[Usuario, Depends(require_roles("ADMIN", "AUDITOR"))]
IdPersona = Annotated[int, Path(gt=0, le=2147483647)]


def _existe(conn: Connection, coleccion: str, id_: int) -> bool:
    """Si la fila sigue en pie, sin cargar el expediente de nadie."""
    if coleccion == "miembros":
        tabla, columna = gobierno._MIEMBRO, gobierno._MIEMBRO.c.IdMiembro
        consulta = select(columna)
    else:
        tabla, columna = comites._INTEGRANTE, comites._INTEGRANTE.c.IdIntegrante
        comite = comites._COMITE
        consulta = select(columna).join(
            comite,
            (comite.c.IdComite == tabla.c.IdComite)
            & (comite.c.IdEntidad == tabla.c.IdEntidad)
            & (comite.c.Estado == "A"),
        )
    consulta = consulta.where(
        gobierno._de_la_entidad(tabla),
        columna == id_,
        tabla.c.FechaAnulacionUTC.is_(None),
    )
    return conn.execute(consulta).first() is not None


def _exigir_fila(conn: Connection, coleccion: str, id_: int) -> None:
    if _existe(conn, coleccion, id_):
        return
    if coleccion == "miembros":
        gobierno._miembro({}, id_)
    raise problema(404, "INTEGRANTE_NO_ENCONTRADO", "El integrante no existe.")


def _bloqueado(conn: Connection) -> _Datos:
    """Para escribir solo hace falta quién es quién entre las filas."""
    comites._bloquear(conn)
    return _cargar(conn, _Conocidos({}, False))


@router.get("/impedimentos", response_model=list[str])
def preguntas(
    _usuario: gobierno.Administra,
    cargo: Annotated[
        Literal["Representante", "Vocal", "Gerente", "GerenteSubrogante"] | None,
        Query(),
    ] = None,
    tipo_comite: Annotated[comites.TipoComite | None, Query(alias="tipoComite")] = None,
) -> list[str]:
    """Las preguntas de impedimentos para el formulario de alta."""
    if (cargo is None) == (tipo_comite is None):
        raise gobierno._datos("Indique un cargo o un tipo de comité.")
    return reglas.codigos(cargo, tipo_comite)


@router.get("/{tipo}/{id_persona}/expediente", response_model=ExpedienteGobierno)
def consultar_expediente(
    tipo: Coleccion, id_persona: IdPersona, conn: gobierno.Db, _usuario: Lee
) -> ExpedienteGobierno:
    return _expediente(conn, tipo, id_persona)


@router.post(
    "/{tipo}/{id_persona}/declaraciones",
    status_code=201,
    response_model=ExpedienteGobierno,
)
def declarar(
    tipo: Coleccion,
    id_persona: IdPersona,
    datos: DeclaracionNueva,
    request: Request,
    usuario: gobierno.Administra,
    conn: gobierno.Db,
) -> ExpedienteGobierno:
    """De quien ya está en el cargo, un impedimento se guarda y se avisa: no lo cesa."""
    with gobierno._operacion(
        "ORG_DECLARACION_REGISTRADA", _T_DECLARACION, usuario, request, conn
    ) as registro:
        s = _sujeto(_bloqueado(conn), tipo, id_persona)
        validar_declaracion(datos, s.cargo, s.tipo_comite)
        id_ = guardar_declaracion(conn, tipo, id_persona, datos, datos.motivo, usuario)
        gobierno._confirmar(
            registro,
            conn,
            id_,
            {"idDeclaracion": id_, "motivo": datos.motivo} | _de_fila(tipo, id_persona),
        )
    return _expediente(conn, tipo, id_persona)


@router.post(
    "/{tipo}/{id_persona}/parentescos",
    status_code=201,
    response_model=ExpedienteGobierno,
)
def registrar_parentesco(
    tipo: Coleccion,
    id_persona: IdPersona,
    datos: ParentescoAlta,
    request: Request,
    usuario: gobierno.Administra,
    conn: gobierno.Db,
) -> ExpedienteGobierno:
    """Es un hecho: se guarda. Lo que impide es registrar el cargo."""
    with gobierno._operacion(
        "ORG_PARENTESCO_REGISTRADO", _T_PARENTESCO, usuario, request, conn
    ) as registro:
        if (datos.id_miembro is None) == (datos.id_integrante is None):
            raise gobierno._datos("Indique un miembro o un integrante.")
        if (datos.vinculo in reglas.SIN_GRADO) != (datos.grado is None):
            raise gobierno._datos(
                "El grado corresponde a la consanguinidad y a la afinidad."
            )
        otra = (
            ("miembros", datos.id_miembro)
            if datos.id_miembro is not None
            else ("integrantes", datos.id_integrante or 0)
        )
        cargados = _bloqueado(conn)
        s = _sujeto(cargados, tipo, id_persona)
        t = _sujeto(cargados, *otra)
        if s.persona == t.persona:
            raise gobierno._datos("El parentesco es entre dos personas distintas.")
        if datos.referencia_autorizacion is not None and not (
            reglas.admite_autorizacion(s.cargo or "", t.cargo or "")
        ):
            raise gobierno._datos(
                "La autorización solo admite el parentesco entre vocales."
            )
        pareja = {s.persona, t.persona}
        if any(
            p["Vinculo"] == datos.vinculo
            and {cargados.personas[_clave(p, lado)] for lado in "AB"} == pareja
            for p in cargados.parentescos
        ):
            raise problema(
                409, "PARENTESCO_DUPLICADO", "Ese parentesco ya está registrado."
            )
        id_ = conn.execute(
            insert(_PARENTESCO)
            .values(
                **_de_fila(tipo, id_persona, "A"),
                **_de_fila(*otra, "B"),
                Vinculo=datos.vinculo,
                Grado=datos.grado,
                ReferenciaAutorizacion=datos.referencia_autorizacion,
                RegistradoPor=exigir_id_interno(usuario.interno()),
            )
            .returning(_PARENTESCO.c.IdParentesco)
        ).scalar_one()
        gobierno._confirmar(registro, conn, id_, {"idParentesco": id_})
    return _expediente(conn, tipo, id_persona)


def _anular(
    conn: Connection,
    tabla: Any,
    columna: Any,
    id_: int,
    datos: AnulacionExpediente,
    usuario: Usuario,
    no_existe: Callable[[], Exception],
) -> Fila:
    """Bloquea, comprueba la versión y anula. Devuelve la fila de antes."""
    comites._bloquear(conn)
    fila = (
        conn.execute(
            select(tabla).where(gobierno._de_la_entidad(tabla), columna == id_)
        )
        .mappings()
        .first()
    )
    if fila is None:
        raise no_existe()
    if fila["FechaAnulacionUTC"] is not None or fila["Version"] != datos.version:
        raise gobierno._cambiado()
    conn.execute(
        update(tabla)
        .where(gobierno._de_la_entidad(tabla), columna == id_)
        .values(
            FechaAnulacionUTC=func.sysutcdatetime(),
            MotivoAnulacion=datos.motivo,
            AnuladoPor=exigir_id_interno(usuario.interno()),
            Version=tabla.c.Version + 1,
        )
    )
    return fila


@router.post(
    "/parentescos/{id_parentesco}/anulacion", response_model=ExpedienteGobierno
)
def anular_parentesco(
    id_parentesco: IdPersona,
    datos: AnulacionExpediente,
    request: Request,
    usuario: gobierno.Administra,
    conn: gobierno.Db,
) -> ExpedienteGobierno:
    with gobierno._operacion(
        "ORG_PARENTESCO_ANULADO",
        _T_PARENTESCO,
        usuario,
        request,
        conn,
        str(id_parentesco),
    ) as registro:
        fila = _anular(
            conn,
            _PARENTESCO,
            _PARENTESCO.c.IdParentesco,
            id_parentesco,
            datos,
            usuario,
            lambda: problema(
                404, "PARENTESCO_NO_ENCONTRADO", "El parentesco no existe."
            ),
        )
        gobierno._confirmar(
            registro,
            conn,
            id_parentesco,
            {"idParentesco": id_parentesco, "anulado": True},
        )
    # Puede quedar anulado el lado desde el que se anotó: se responde con el que sigue
    for lado in "AB":
        if _existe(conn, *_clave(fila, lado)):
            return _expediente(conn, *_clave(fila, lado))
    return ExpedienteGobierno(
        completo=False,
        faltantes=[],
        no_comprobado=[],
        documentos=[],
        declaracion=None,
        parentescos=[],
        codigos_impedimento=[],
        clases_documento=list(reglas.NOMBRES_CLASE),  # type: ignore[arg-type]
    )


# --- Archivos --------------------------------------------------------------------------


@dataclass(frozen=True)
class Carga:
    datos: DocumentoAlta
    nombre: str
    contenido: bytes


def _carga_invalida() -> HTTPException:
    return problema(422, "CARGA_INVALIDA", "Revise el archivo y sus datos.")


async def recibir(request: Request, _usuario: gobierno.Administra) -> Carga:
    """El mismo lector acotado de los respaldos de Clientes."""
    tipo = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if tipo != "multipart/form-data":
        raise _carga_invalida()
    parser = archivos._FormularioArchivo(
        request.headers,
        archivos._flujo_limitado(request),
        max_files=1,
        max_fields=5,
        max_part_size=256,
    )
    try:
        formulario = await parser.parse()
    except archivos._CargaGrande:
        raise problema_documento(ArchivoMuyGrande()) from None
    except (MultiPartException, MultipartParseError):
        raise _carga_invalida() from None
    try:
        campos = dict(formulario)
        archivo = campos.pop("archivo", None)
        if (
            not parser.completo
            or len(formulario.multi_items()) != len(formulario)
            or not isinstance(archivo, UploadFile)
        ):
            raise _carga_invalida()
        try:
            datos = DocumentoAlta.model_validate(campos)
        except ValidationError:
            raise _carga_invalida() from None
        contenido = await archivo.read(archivos.MAX_BYTES + 1)
        if len(contenido) > archivos.MAX_BYTES:
            raise problema_documento(ArchivoMuyGrande())
        nombre = (archivo.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
        nombre = "".join(c for c in nombre if c.isprintable()).strip()
        # Los que caben en la columna, sin partir un carácter
        nombre = nombre.encode("utf-16-le")[:300].decode("utf-16-le", errors="ignore")
        if not contenido or not nombre:
            raise _carga_invalida()
        return Carga(datos, nombre, contenido)
    finally:
        await formulario.close()


def _exigir_datos_del_documento(datos: DocumentoAlta) -> None:
    if datos.fecha > hoy():
        raise gobierno._fechas(
            "Solo se registran hechos ocurridos: la fecha es futura."
        )
    if (datos.clase == "Capacitacion") != (datos.horas is not None):
        raise gobierno._datos("Las horas corresponden solo a una capacitación.")
    if datos.clase == "Titulo":
        if datos.nivel is None or datos.afin is None:
            raise gobierno._datos(
                "Indique el nivel del título y si es de un área afín."
            )
    elif datos.nivel is not None or datos.afin is not None:
        raise gobierno._datos("El nivel y la afinidad corresponden solo a un título.")


def _guardar_archivo(
    conn: Connection, coleccion: str, id_: int, carga: Carga
) -> tuple[Any, Any]:
    """Valida y guarda antes de bloquear nada."""
    _exigir_datos_del_documento(carga.datos)
    with conn.begin():
        _exigir_fila(conn, coleccion, id_)
    try:
        servicio = obtener_servicio()
        return servicio, servicio.guardar(
            carga.contenido, origen=ORIGEN, analisis_adicional=analizar_clamav
        )
    except AnalisisNoDisponible:
        raise problema(
            503,
            "ANALISIS_NO_DISPONIBLE",
            "No se pudo analizar el archivo. Inténtalo más tarde.",
        ) from None
    except ErrorDocumento as exc:
        raise problema_documento(exc) from None


@router.post(
    "/{tipo}/{id_persona}/documentos",
    status_code=201,
    response_model=ExpedienteGobierno,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["archivo", "clase", "fecha"],
                        "properties": {
                            "archivo": {"type": "string", "format": "binary"},
                            "clase": {"type": "string"},
                            "fecha": {"type": "string", "format": "date"},
                            "horas": {"type": "integer"},
                            "nivel": {"type": "string"},
                            "afin": {"type": "boolean"},
                        },
                    }
                }
            },
        }
    },
)
def cargar_documento(
    tipo: Coleccion,
    id_persona: IdPersona,
    request: Request,
    usuario: gobierno.Administra,
    conn: gobierno.Db,
    carga: Annotated[Carga, Depends(recibir)],
) -> ExpedienteGobierno:
    guardado, fallo = comites._previo(
        lambda: _guardar_archivo(conn, tipo, id_persona, carga)
    )
    escrito = False
    try:
        with gobierno._operacion(
            "ORG_DOCUMENTO_CARGADO", _T_DOCUMENTO, usuario, request, conn
        ) as registro:
            if fallo is not None:
                raise fallo
            assert guardado is not None  # nosec B101 - sin fallo hay archivo
            referencia = guardado[1]
            comites._bloquear(conn)
            _exigir_fila(conn, tipo, id_persona)
            id_ = conn.execute(
                insert(_DOCUMENTO)
                .values(
                    **_de_fila(tipo, id_persona),
                    Clase=carga.datos.clase,
                    ClaveAlmacenamiento=referencia.clave,
                    NombreOriginal=carga.nombre,
                    TipoContenido=referencia.tipo_contenido,
                    TamanoBytes=referencia.tamano,
                    HashSha256=bytes.fromhex(referencia.sha256),
                    Fecha=carga.datos.fecha,
                    Horas=carga.datos.horas,
                    Nivel=carga.datos.nivel,
                    Afin=carga.datos.afin,
                    RegistradoPor=exigir_id_interno(usuario.interno()),
                )
                .returning(_DOCUMENTO.c.IdDocumento)
            ).scalar_one()
            gobierno._confirmar(
                registro,
                conn,
                id_,
                {"idDocumento": id_, "clase": carga.datos.clase}
                | _de_fila(tipo, id_persona),
            )
            # Desde aquí un fallo del COMMIT es incierto: lo resuelve la limpieza
            escrito = True
    except Exception:
        if guardado is not None and not escrito:
            guardado[0].eliminar(guardado[1].clave)
        raise
    return _expediente(conn, tipo, id_persona)


def _no_hay_documento() -> Exception:
    return problema(404, "DOCUMENTO_NO_ENCONTRADO", "El documento no existe.")


@router.post("/documentos/{id_documento}/anulacion", response_model=ExpedienteGobierno)
def anular_documento(
    id_documento: IdPersona,
    datos: AnulacionExpediente,
    request: Request,
    usuario: gobierno.Administra,
    conn: gobierno.Db,
) -> ExpedienteGobierno:
    """El papel deja de contar; no se borra."""
    with gobierno._operacion(
        "ORG_DOCUMENTO_ANULADO",
        _T_DOCUMENTO,
        usuario,
        request,
        conn,
        str(id_documento),
    ) as registro:
        fila = _anular(
            conn,
            _DOCUMENTO,
            _DOCUMENTO.c.IdDocumento,
            id_documento,
            datos,
            usuario,
            _no_hay_documento,
        )
        gobierno._confirmar(
            registro,
            conn,
            id_documento,
            {"idDocumento": id_documento, "clase": fila["Clase"], "anulado": True},
        )
    return _expediente(conn, *_clave(fila))


@router.get(
    "/documentos/{id_documento}/contenido",
    responses=respuestas_documento("Archivo analizado, entregado como descarga."),
    response_class=Response,
)
def contenido(
    id_documento: IdPersona, request: Request, usuario: Lee, conn: gobierno.Db
) -> Response:
    with conn.begin():
        fila = (
            conn.execute(
                _vigentes_de(_DOCUMENTO, _DOCUMENTO.c.IdDocumento).where(
                    _DOCUMENTO.c.IdDocumento == id_documento
                )
            )
            .mappings()
            .first()
        )
    if fila is None:
        raise _no_hay_documento()
    try:
        documento = obtener_servicio().leer(fila["ClaveAlmacenamiento"])
    except ErrorDocumento as exc:
        raise problema_documento(exc) from None
    if documento.tipo_contenido != fila["TipoContenido"] or not compare_digest(
        sha256(documento.contenido).digest(), bytes(fila["HashSha256"])
    ):
        raise problema(
            503,
            "ALMACENAMIENTO_NO_DISPONIBLE",
            "No se pudo verificar la integridad del archivo.",
        )
    # Sin evento en la bitácora no se entrega
    with gobierno._operacion(
        "ORG_DOCUMENTO_DESCARGADO",
        _T_DOCUMENTO,
        usuario,
        request,
        conn,
        str(id_documento),
    ) as registro:
        gobierno._confirmar(
            registro,
            conn,
            id_documento,
            {"idDocumento": id_documento, "clase": fila["Clase"]}
            | _de_fila(*_clave(fila)),
        )
    return respuesta_documento(documento, fila["NombreOriginal"])
