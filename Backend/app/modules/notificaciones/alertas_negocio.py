"""NOT-I04 · Alertas de negocio: evaluación programada de las reglas y consulta. Tomarlas,
atenderlas y reasignarlas está en alertas_atencion.py.

Una alerta sin cerrar por regla y objeto. Si la condición desaparece, deja de estar vigente
y se cierra solo si ya fue atendida; si reaparece sin haberse cerrado, vuelve a estar
vigente; si se cerró, nace otra. Los datos del negocio se leen sin bloqueos propios: solo
se bloquean la regla y sus alertas.
"""

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import (
    Connection,
    DateTime,
    Integer,
    Numeric,
    String,
    and_,
    case,
    column,
    func,
    insert,
    literal,
    or_,
    select,
    table,
    update,
)

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, Money
from app.core.database.db import get_engine
from app.core.database.entidad import id_actual
from app.core.tareas.ejecutor import Conteo
from app.core.trazabilidad import trace_id
from app.modules.contabilidad.calendario_anual_repository import ultima_fecha
from app.modules.contabilidad.service import ZONA_ECUADOR
from app.modules.notificaciones import eventos
from app.modules.notificaciones.reglas_negocio import (
    CATALOGO,
    REGLA,
    CodigoRegla,
    Unidad,
    destinatarios,
    nombres_de_responsables,
    utc,
)
from app.modules.organizacion.organigrama import Nombres

logger = logging.getLogger(__name__)

TABLA = "Notificaciones.AlertaNegocio"

# La tarea corre cada 5 min con segundos de diferencia: sin este margen, una regla de
# 5 min se evaluaría cada 10
_MARGEN = timedelta(seconds=60)

ALERTA = table(
    "AlertaNegocio",
    column("IdEntidad"),
    column("IdAlerta"),
    column("CodigoRegla"),
    column("Referencia"),
    column("ValorObservado", Numeric(18, 2)),
    column("UmbralAplicado", Numeric(18, 2)),
    column("IdUsuarioResponsable"),
    column("IdCargoResponsable"),
    column("Estado"),
    column("Vigente"),
    column("Cerrada"),
    column("CreadaUtc", DateTime),
    column("TraceId"),
    column("Version"),
    schema="Notificaciones",
)
_CUENTA = table(
    "Cuenta",
    column("IdEntidad"),
    column("IdCuenta"),
    column("NumeroCuenta"),
    column("Saldo", Numeric(18, 2)),
    schema="Cuentas",
)
_BOVEDA = table(
    "Boveda",
    column("IdEntidad"),
    column("IdBoveda"),
    column("CodigoBoveda"),
    column("IdAgencia"),
    column("LimiteMinimo", Numeric(18, 2)),
    column("LimiteMaximo", Numeric(18, 2)),
    column("SaldoActual", Numeric(18, 2)),
    column("Estado"),
    schema="Boveda",
)
_NOVEDAD = table(
    "NovedadCajero",
    column("IdEntidad"),
    column("IdNovedad"),
    column("FechaVencimiento", DateTime),
    column("FechaResolucion", DateTime),
    schema="Boveda",
)
_JORNADA = table(
    "JornadasCaja",
    column("IdEntidad"),
    column("IdJornadaCaja"),
    column("IdCajaFisica"),
    column("Estado"),
    schema="Caja",
)
_CAJA = table(
    "CajaFisica",
    column("IdEntidad"),
    column("IdCajaFisica"),
    column("CodigoCaja"),
    column("IdAgencia"),
    column("LimiteEfectivoCaja", Numeric(18, 2)),
    schema="Caja",
)

EstadoAlerta = Literal["Pendiente", "EnAtencion", "Atendida"]


# --- Condiciones -------------------------------------------------------------------


@dataclass(frozen=True)
class Hallazgo:
    referencia: str
    valor: Decimal
    limite: Decimal  # en la misma unidad que el valor


def _saldos_negativos(
    conn: Connection, umbral: Decimal, _ahora: datetime
) -> list[Hallazgo]:
    filas = conn.execute(
        select(_CUENTA.c.IdCuenta, _CUENTA.c.Saldo).where(
            _CUENTA.c.IdEntidad == id_actual(), _CUENTA.c.Saldo < umbral
        )
    )
    return [Hallazgo(f"CUENTA:{f.IdCuenta}", f.Saldo, umbral) for f in filas]


def _bovedas(conn: Connection) -> Iterable[Any]:
    return conn.execute(
        select(_BOVEDA).where(
            _BOVEDA.c.IdEntidad == id_actual(), _BOVEDA.c.Estado == "A"
        )
    )


def _bovedas_bajas(
    conn: Connection, umbral: Decimal, _ahora: datetime
) -> list[Hallazgo]:
    return [
        Hallazgo(f"BOVEDA:{f.IdBoveda}", f.SaldoActual, limite)
        for f in _bovedas(conn)
        if f.LimiteMinimo is not None
        and f.SaldoActual < (limite := f.LimiteMinimo * umbral / 100)
    ]


def _limites_superados(
    conn: Connection, umbral: Decimal, _ahora: datetime
) -> list[Hallazgo]:
    from app.modules.caja import service as caja

    hallazgos = [
        Hallazgo(f"BOVEDA:{f.IdBoveda}", f.SaldoActual, limite)
        for f in _bovedas(conn)
        if f.LimiteMaximo is not None
        and f.SaldoActual > (limite := f.LimiteMaximo * umbral / 100)
    ]
    jornadas = conn.execute(
        select(
            _JORNADA.c.IdJornadaCaja, _CAJA.c.IdCajaFisica, _CAJA.c.LimiteEfectivoCaja
        )
        .join_from(
            _JORNADA,
            _CAJA,
            and_(
                _CAJA.c.IdEntidad == _JORNADA.c.IdEntidad,
                _CAJA.c.IdCajaFisica == _JORNADA.c.IdCajaFisica,
            ),
        )
        .where(
            _JORNADA.c.IdEntidad == id_actual(),
            _JORNADA.c.Estado == "ABIERTA",
            _CAJA.c.LimiteEfectivoCaja.is_not(None),
        )
    ).all()
    for j in jornadas:
        saldo = caja.saldo_esperado(caja.totales_cuadre_jornada(conn, j.IdJornadaCaja))
        limite = j.LimiteEfectivoCaja * umbral / 100
        if saldo > limite:
            hallazgos.append(Hallazgo(f"CAJA:{j.IdCajaFisica}", saldo, limite))
    return hallazgos


def _novedades_vencidas(
    conn: Connection, umbral: Decimal, ahora: datetime
) -> list[Hallazgo]:
    # FechaVencimiento se guarda en hora de Ecuador, sin zona
    local = ahora.astimezone(ZONA_ECUADOR).replace(tzinfo=None)
    filas = conn.execute(
        select(_NOVEDAD.c.IdNovedad, _NOVEDAD.c.FechaVencimiento).where(
            _NOVEDAD.c.IdEntidad == id_actual(),
            _NOVEDAD.c.FechaResolucion.is_(None),
            _NOVEDAD.c.FechaVencimiento <= local - timedelta(days=int(umbral)),
        )
    )
    return [
        Hallazgo(
            f"NOVEDAD:{f.IdNovedad}",
            Decimal((local - f.FechaVencimiento).days),
            umbral,
        )
        for f in filas
    ]


def polizas_por_caducar(
    polizas: Iterable[tuple[int, date]], umbral: Decimal, hoy: date
) -> list[Hallazgo]:
    """(id, fecha en que caduca) → las que caducan dentro de `umbral` días. Sin fuente de
    datos todavía: la regla no se puede activar (ver CATALOGO)."""
    return [
        Hallazgo(f"POLIZA:{id_}", Decimal(dias), umbral)
        for id_, caduca in polizas
        if 0 <= (dias := (caduca - hoy).days) <= umbral
    ]


def _calendario_por_vencer(
    conn: Connection, umbral: Decimal, ahora: datetime
) -> list[Hallazgo]:
    """Faltan `umbral` días o menos para que termine el calendario contable. Al generar el
    año siguiente (E4-05) deja de cumplirse. Sin calendario no hay nada que avisar."""
    ultima = ultima_fecha(conn)
    if ultima is None:
        return []
    faltan = (ultima - ahora.astimezone(ZONA_ECUADOR).date()).days
    if faltan > umbral:
        return []
    return [Hallazgo(f"CALENDARIO:{ultima.year + 1}", Decimal(max(faltan, 0)), umbral)]


_CONDICIONES: dict[str, Callable[[Connection, Decimal, datetime], list[Hallazgo]]] = {
    "SALDO_NEGATIVO": _saldos_negativos,
    "SALDO_BOVEDA_BAJO": _bovedas_bajas,
    "LIMITE_SUPERADO": _limites_superados,
    "EXCEPCION_VENCIDA": _novedades_vencidas,
    "CALENDARIO_POR_VENCER": _calendario_por_vencer,
}


# --- Evaluación --------------------------------------------------------------------


def _vencida(regla: Mapping[str, Any], ahora: datetime) -> bool:
    ultima = utc(regla["UltimaEvaluacionUtc"])
    espera = timedelta(minutes=regla["FrecuenciaMinutos"]) - _MARGEN
    return ultima is None or ahora - ultima >= espera


def _activas() -> Any:
    return select(REGLA).where(
        REGLA.c.IdEntidad == id_actual(), REGLA.c.Activa == literal(1)
    )


def _abiertas(codigo: str) -> tuple[Any, ...]:
    return (
        ALERTA.c.IdEntidad == id_actual(),
        ALERTA.c.CodigoRegla == codigo,
        ALERTA.c.Cerrada == literal(0),
    )


def dejar_de_vigilar(conn: Connection, codigo: str, *referencias: str) -> None:
    """Las alertas dejan de estar vigentes y se cierran las ya atendidas. Sin referencias,
    todas las de la regla: apagada, nadie volvería a evaluarlas."""
    donde = [*_abiertas(codigo), ALERTA.c.Vigente == literal(1)]
    if referencias:
        donde.append(ALERTA.c.Referencia.in_(referencias))
    conn.execute(
        update(ALERTA)
        .where(*donde)
        .values(
            Vigente=0,
            Cerrada=case((ALERTA.c.Estado == "Atendida", 1), else_=0),
            Version=ALERTA.c.Version + 1,
        )
    )


def _reabrir(conn: Connection, codigo: str, hallazgo: Hallazgo) -> bool:
    """Conserva a quien la tiene a cargo, pero muestra lo que se observa ahora."""
    resultado = conn.execute(
        update(ALERTA)
        .where(*_abiertas(codigo), ALERTA.c.Referencia == hallazgo.referencia)
        .values(
            Vigente=1,
            ValorObservado=hallazgo.valor,
            UmbralAplicado=hallazgo.limite,
            Version=ALERTA.c.Version + 1,
        )
        .returning(ALERTA.c.IdAlerta)
    )
    return resultado.first() is not None


def _crear(
    conn: Connection, regla: Mapping[str, Any], hallazgo: Hallazgo
) -> int | None:
    """Su id, o None si ya había una sin cerrar. Comprueba e inserta en una sola
    sentencia; la segunda red es el índice único."""
    abierta = (
        select(ALERTA.c.IdAlerta)
        .with_hint(ALERTA, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
        .where(*_abiertas(regla["Codigo"]), ALERTA.c.Referencia == hallazgo.referencia)
    )
    valores = {
        "IdEntidad": literal(id_actual(), Integer),
        "CodigoRegla": literal(regla["Codigo"], String),
        "Referencia": literal(hallazgo.referencia, String),
        "ValorObservado": literal(hallazgo.valor, Numeric(18, 2)),
        "UmbralAplicado": literal(hallazgo.limite, Numeric(18, 2)),
        "IdUsuarioResponsable": literal(regla["IdUsuarioResponsable"], Integer),
        "IdCargoResponsable": literal(regla["IdCargoResponsable"], Integer),
        "TraceId": literal(trace_id(), String),
    }
    # Con la fila devuelta y no con rowcount: el driver puede contar una inserción que,
    # tras esperar a otra ejecución, no insertó nada
    resultado = conn.execute(
        insert(ALERTA)
        .from_select(list(valores), select(*valores.values()).where(~abierta.exists()))
        .returning(ALERTA.c.IdAlerta)
    )
    return resultado.scalar_one_or_none()


def _evaluar(
    conn: Connection, regla: Mapping[str, Any], ahora: datetime
) -> tuple[list[int], int]:
    """(alertas nuevas, cuántas cambiaron de vigencia)."""
    codigo = regla["Codigo"]
    hallazgos = _CONDICIONES[codigo](conn, regla["Umbral"], ahora)
    abiertas = {
        f.Referencia: bool(f.Vigente)
        for f in conn.execute(
            select(ALERTA.c.Referencia, ALERTA.c.Vigente).where(*_abiertas(codigo))
        )
    }
    nuevas: list[int] = []
    cambios = 0
    for hallazgo in hallazgos:
        if abiertas.pop(hallazgo.referencia, False):
            continue
        if _reabrir(conn, codigo, hallazgo):
            cambios += 1
        elif (id_alerta := _crear(conn, regla, hallazgo)) is not None:
            nuevas.append(id_alerta)
    for referencia in (r for r, vigente in abiertas.items() if vigente):
        dejar_de_vigilar(conn, codigo, referencia)
        cambios += 1
    return nuevas, cambios


def _evaluar_en_transaccion(
    previa: Mapping[str, Any], ahora: datetime
) -> tuple[int, int] | None:
    """None si otra ejecución ya la evaluó o si la regla cambió desde que se leyó: queda
    para la próxima corrida. La fila de la regla serializa a las demás."""
    codigo = previa["Codigo"]
    # SeguridadDB antes de la transacción. Si no responde, la regla falla entera y se
    # reintenta: una alerta guardada sin su aviso no se avisaría nunca
    with get_engine("seguridad").connect() as conn:
        avisar = destinatarios(
            conn, previa["IdUsuarioResponsable"], previa["IdCargoResponsable"]
        )
    with get_engine("cooperativa").begin() as conn:
        fila = (
            conn.execute(
                _activas()
                .with_hint(REGLA, "WITH (UPDLOCK, ROWLOCK)", "mssql")
                .where(REGLA.c.Codigo == codigo)
            )
            .mappings()
            .first()
        )
        if fila is None or not _vencida(regla := dict(fila), ahora):
            return None
        if regla["Version"] != previa["Version"]:
            return None
        nuevas, cambios = _evaluar(conn, regla, ahora)
        if nuevas:
            # En la misma transacción: se guardan las alertas con su aviso, o nada
            eventos.alertas_negocio_creadas(
                conn, avisar, CATALOGO[codigo].nombre, nuevas
            )
        conn.execute(
            update(REGLA)
            .where(REGLA.c.IdEntidad == id_actual(), REGLA.c.Codigo == codigo)
            .values(UltimaEvaluacionUtc=ahora.replace(tzinfo=None))
        )
    if nuevas and not avisar:
        logger.warning("regla de negocio %s: su responsable ya no está activo", codigo)
    return len(nuevas), cambios


def ejecutar(ahora: datetime | None = None) -> Conteo:
    """Tarea NOT_EVALUAR_REGLAS. Una transacción por regla: si una falla, las demás
    siguen y la ejecución queda como parcial."""
    ahora = ahora or datetime.now(UTC)
    with get_engine("cooperativa").connect() as conn:
        pendientes = [
            regla
            for f in conn.execute(_activas()).mappings()
            if _vencida(regla := {str(k): v for k, v in f.items()}, ahora)
        ]
    conteo = Conteo()
    for regla in pendientes:
        try:
            resultado = _evaluar_en_transaccion(regla, ahora)
        except Exception as error:  # noqa: BLE001 - una regla no detiene a las demás
            # Solo el tipo: el mensaje del driver puede traer datos
            logger.warning(
                "regla de negocio %s fallida tipo=%s",
                regla["Codigo"],
                type(error).__name__,
            )
            conteo.errores += 1
            continue
        if resultado is not None:
            conteo.procesados += 1
            conteo.modificados += sum(resultado)
    return conteo


# --- Consulta ----------------------------------------------------------------------


@dataclass(frozen=True)
class Alcance:
    """Quién consulta, los cargos que ocupa hoy y si ve todas las alertas o solo las
    suyas y las de esos cargos."""

    todas: bool
    usuario: int
    cargos: frozenset[int] = frozenset()

    def es_responsable(self, alerta: Mapping[str, Any]) -> bool:
        return (
            alerta["IdUsuarioResponsable"] == self.usuario
            or alerta["IdCargoResponsable"] in self.cargos
        )


@dataclass(frozen=True)
class FiltrosAlertas:
    regla: CodigoRegla | None = None
    estado: EstadoAlerta | None = None
    id_usuario_responsable: int | None = None
    id_cargo_responsable: int | None = None
    antiguedad_dias: int | None = None
    abiertas: bool = False
    mias: bool = False


class AlertaNegocioItem(CamelModel):
    id_alerta: int
    codigo_regla: str
    nombre_regla: str
    referencia: str
    descripcion: str
    valor_observado: Money
    umbral_aplicado: Money
    unidad: Unidad
    id_usuario_responsable: int | None
    id_cargo_responsable: int | None
    nombre_responsable: str | None
    estado: EstadoAlerta
    vigente: bool
    creada_utc: datetime
    version: int


class PageAlertasNegocio(CamelModel):
    items: list[AlertaNegocioItem]
    page: int
    page_size: int
    total: int


class TotalPendientes(CamelModel):
    total: int


_ABIERTAS = ("Pendiente", "EnAtencion")


def _suyas(alcance: Alcance) -> Any:
    return or_(
        ALERTA.c.IdUsuarioResponsable == alcance.usuario,
        ALERTA.c.IdCargoResponsable.in_(sorted(alcance.cargos)),
    )


def _visibles(alcance: Alcance) -> list[Any]:
    condiciones = [ALERTA.c.IdEntidad == id_actual()]
    if not alcance.todas:
        condiciones.append(_suyas(alcance))
    return condiciones


def _final(numero: object) -> str:
    return str(numero or "").strip()[-4:]


# Tipo de referencia → su id, lo que se lee y cómo se muestra. Nunca el socio
_OBJETOS: dict[str, tuple[Any, tuple[Any, ...], Callable[[Any], str]]] = {
    "CUENTA": (
        _CUENTA.c.IdCuenta,
        (_CUENTA.c.NumeroCuenta,),
        lambda f: f"Cuenta terminada en {_final(f.NumeroCuenta)}",
    ),
    "BOVEDA": (
        _BOVEDA.c.IdBoveda,
        (_BOVEDA.c.CodigoBoveda, _BOVEDA.c.IdAgencia),
        lambda f: f"Bóveda {f.CodigoBoveda}, agencia {str(f.IdAgencia).strip()}",
    ),
    "CAJA": (
        _CAJA.c.IdCajaFisica,
        (_CAJA.c.CodigoCaja, _CAJA.c.IdAgencia),
        lambda f: f"Caja {f.CodigoCaja}, agencia {str(f.IdAgencia).strip()}",
    ),
}
# Sin consulta: lo que no está en _OBJETOS o ya no existe
_GENERICAS = {
    "CUENTA": "Cuenta",
    "BOVEDA": "Bóveda",
    "CAJA": "Caja",
    "NOVEDAD": "Diferencia de cajero n.º {}",
    "POLIZA": "Póliza n.º {}",
    "CALENDARIO": "Falta generar el calendario contable de {}",
}


def _descripciones(conn: Connection, referencias: set[str]) -> dict[str, str]:
    """Una consulta por tipo de objeto, no por alerta."""
    textos: dict[str, str] = {}
    por_tipo: dict[str, list[int]] = {}
    for referencia in referencias:
        tipo, _, numero = referencia.partition(":")
        textos[referencia] = _GENERICAS[tipo].format(numero)
        if tipo in _OBJETOS:
            por_tipo.setdefault(tipo, []).append(int(numero))
    for tipo, ids in por_tipo.items():
        id_, columnas, mostrar = _OBJETOS[tipo]
        for fila in conn.execute(
            select(id_.label("id"), *columnas).where(
                id_.table.c.IdEntidad == id_actual(), id_.in_(sorted(ids))
            )
        ):
            textos[f"{tipo}:{fila.id}"] = mostrar(fila)
    return textos


def items_de(
    conn: Connection, filas: list[dict[str, Any]], nombres: Nombres | None = None
) -> list[AlertaNegocioItem]:
    descripciones = _descripciones(conn, {f["Referencia"] for f in filas})
    nombres = nombres or nombres_de_responsables(
        (f["IdUsuarioResponsable"], f["IdCargoResponsable"]) for f in filas
    )
    return [_item(f, descripciones, nombres) for f in filas]


def _item(
    fila: Mapping[str, Any], descripciones: Mapping[str, str], nombres: Nombres
) -> AlertaNegocioItem:
    regla = CATALOGO[fila["CodigoRegla"]]
    return AlertaNegocioItem(
        id_alerta=fila["IdAlerta"],
        codigo_regla=fila["CodigoRegla"],
        nombre_regla=regla.nombre,
        referencia=fila["Referencia"],
        descripcion=descripciones[fila["Referencia"]],
        valor_observado=fila["ValorObservado"],
        umbral_aplicado=fila["UmbralAplicado"],
        unidad=regla.unidad_valor,
        id_usuario_responsable=fila["IdUsuarioResponsable"],
        id_cargo_responsable=fila["IdCargoResponsable"],
        nombre_responsable=nombres.de(
            fila["IdUsuarioResponsable"], fila["IdCargoResponsable"]
        ),
        estado=fila["Estado"],
        vigente=bool(fila["Vigente"]),
        creada_utc=fila["CreadaUtc"].replace(tzinfo=UTC),
        version=fila["Version"],
    )


def listar(
    conn: Connection,
    alcance: Alcance,
    filtros: FiltrosAlertas,
    page: int,
    page_size: int,
) -> PageAlertasNegocio:
    donde = _visibles(alcance)
    if filtros.regla is not None:
        donde.append(ALERTA.c.CodigoRegla == filtros.regla)
    if filtros.estado is not None:
        donde.append(ALERTA.c.Estado == filtros.estado)
    if filtros.id_usuario_responsable is not None:
        donde.append(ALERTA.c.IdUsuarioResponsable == filtros.id_usuario_responsable)
    if filtros.id_cargo_responsable is not None:
        donde.append(ALERTA.c.IdCargoResponsable == filtros.id_cargo_responsable)
    if filtros.antiguedad_dias is not None:
        corte = datetime.now(UTC) - timedelta(days=filtros.antiguedad_dias)
        donde.append(ALERTA.c.CreadaUtc <= corte.replace(tzinfo=None))
    if filtros.abiertas:
        donde.append(ALERTA.c.Estado.in_(_ABIERTAS))
    if filtros.mias:
        donde.append(_suyas(alcance))
    total = _contar(conn, donde)
    filas = conn.execute(
        select(ALERTA)
        .where(*donde)
        .order_by(ALERTA.c.IdAlerta.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).mappings()
    return PageAlertasNegocio(
        items=items_de(conn, [{str(k): v for k, v in f.items()} for f in filas]),
        page=page,
        page_size=page_size,
        total=total,
    )


def _contar(conn: Connection, donde: list[Any]) -> int:
    return conn.execute(
        select(func.count()).select_from(ALERTA).where(*donde)
    ).scalar_one()


def contar_pendientes(conn: Connection, alcance: Alcance) -> TotalPendientes:
    """Las que esperan a quien consulta, también si es ADMIN o SUPERVISOR."""
    donde = [
        ALERTA.c.IdEntidad == id_actual(),
        ALERTA.c.Estado.in_(_ABIERTAS),
        _suyas(alcance),
    ]
    return TotalPendientes(total=_contar(conn, donde))


def exigir_visible(
    conn: Connection, alcance: Alcance, id_alerta: int, *, bloquear: bool = False
) -> dict[str, Any]:
    consulta = select(ALERTA).where(*_visibles(alcance), ALERTA.c.IdAlerta == id_alerta)
    if bloquear:
        consulta = consulta.with_hint(ALERTA, "WITH (UPDLOCK, ROWLOCK)", "mssql")
    fila = conn.execute(consulta).mappings().first()
    if fila is None:
        # Igual para la que no existe y para la que es de otra persona
        raise problema(404, "ALERTA_NO_ENCONTRADA", "La alerta no existe.")
    return {str(k): v for k, v in fila.items()}
