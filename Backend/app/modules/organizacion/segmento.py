"""PAR-003 · Segmento de la cooperativa por activos, con vigencia e historial.

JPRFM L1 T2 cap. XXXVI arts. 1 y 2: se ubica con los activos al 31 de diciembre (o los
últimos estados disponibles), rige desde el 1 de junio y quien baja de segmento sigue un
año más con las reglas del anterior. Las reglas que dependan del segmento preguntan por
`vigente(conn, fecha_de_la_operacion)`.
"""

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import Connection, column, insert, select, table, update

from app.core.api.errors import problema

_HISTORIAL = table(
    "SegmentoEntidad",
    column("Anio"),
    column("FechaCorte"),
    column("ActivosCorte"),
    column("Segmento"),
    column("VigenteDesde"),
    column("VigenteHasta"),
    column("RegistradoPor"),
    schema="Organizacion",
)
_LIMITES = table(
    "LimiteSegmento",
    column("VigenteDesde"),
    column("Segmento"),
    column("ActivosDesde"),
    schema="Organizacion",
)


def calcular(activos: Decimal, limites: list[tuple[int, Decimal]]) -> int:
    """Primer segmento cuyo límite superan los activos; si ninguno, el 5."""
    return next((s for s, desde in sorted(limites) if activos > desde), 5)


def rige_desde(anio: int, anterior: int | None, nuevo: int) -> date:
    """Un número mayor es un segmento inferior: se aplica un año después."""
    baja = anterior is not None and nuevo > anterior
    return date(anio + 1 if baja else anio, 6, 1)


def vigente(conn: Connection, fecha: date) -> int | None:
    """None: sin historial que cubra la fecha; vale el segmento de la ficha."""
    return conn.execute(
        select(_HISTORIAL.c.Segmento)
        .where(
            _HISTORIAL.c.VigenteDesde <= fecha,
            (_HISTORIAL.c.VigenteHasta.is_(None))
            | (_HISTORIAL.c.VigenteHasta >= fecha),
        )
        .order_by(_HISTORIAL.c.VigenteDesde.desc(), _HISTORIAL.c.Anio.desc())
        .limit(1)
    ).scalar_one_or_none()


def _proyeccion():
    c = _HISTORIAL.c
    return select(
        c.Anio.label("anio"),
        c.FechaCorte.label("fecha_corte"),
        c.ActivosCorte.label("activos_corte"),
        c.Segmento.label("segmento"),
        c.VigenteDesde.label("vigente_desde"),
        c.VigenteHasta.label("vigente_hasta"),
    )


def historial(conn: Connection) -> list[dict]:
    consulta = _proyeccion().order_by(_HISTORIAL.c.Anio.desc())
    return [dict(f) for f in conn.execute(consulta).mappings()]


def registrar(
    conn: Connection,
    *,
    anio: int,
    fecha_corte: date,
    activos: Decimal,
    segmento_ficha: int | None,
    usuario: int,
) -> dict:
    """Calcula y agrega el año en la transacción del llamador; no reescribe historia."""
    ultimo = (
        conn.execute(
            _proyeccion()
            .order_by(_HISTORIAL.c.Anio.desc())
            .limit(1)
            .with_hint(_HISTORIAL, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")
        )
        .mappings()
        .one_or_none()
    )
    if ultimo is not None and anio <= ultimo["anio"]:
        raise problema(
            409,
            "SEGMENTO_YA_REGISTRADO",
            "Ya existe el segmento de ese año o de uno posterior.",
        )
    limites = [
        (f["Segmento"], Decimal(f["ActivosDesde"]), f["VigenteDesde"])
        for f in conn.execute(
            select(
                _LIMITES.c.Segmento, _LIMITES.c.ActivosDesde, _LIMITES.c.VigenteDesde
            ).where(_LIMITES.c.VigenteDesde <= date(anio, 6, 1))
        ).mappings()
    ]
    if not limites:
        raise problema(
            409, "LIMITES_SEGMENTO_NO_CONFIGURADOS", "Faltan los límites del año."
        )
    ultima_norma = max(vigencia for _, _, vigencia in limites)
    segmento = calcular(activos, [(s, d) for s, d, v in limites if v == ultima_norma])
    anterior = ultimo["segmento"] if ultimo is not None else segmento_ficha
    desde = rige_desde(anio, anterior, segmento)
    conn.execute(
        update(_HISTORIAL)
        .where(_HISTORIAL.c.VigenteHasta.is_(None))
        # Un año que nunca llegó a regir queda superado el mismo día, no invertido
        .values(
            VigenteHasta=max(
                desde - timedelta(days=1), ultimo["vigente_desde"] if ultimo else desde
            )
        )
    )
    fila = {
        "anio": anio,
        "fecha_corte": fecha_corte,
        "activos_corte": activos,
        "segmento": segmento,
        "vigente_desde": desde,
        "vigente_hasta": None,
    }
    conn.execute(
        insert(_HISTORIAL).values(
            Anio=anio,
            FechaCorte=fecha_corte,
            ActivosCorte=activos,
            Segmento=segmento,
            VigenteDesde=desde,
            RegistradoPor=usuario,
        )
    )
    return fila
