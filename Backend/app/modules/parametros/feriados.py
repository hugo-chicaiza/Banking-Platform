"""E1-11 (#368) · Feriados nacionales y locales, y su efecto en el calendario contable.

Basado en el trabajo de Elizabeth Mendoza en feat/backend-e111-operational-parameters
(ab2996e): esquemas, validaciones, FERIADO_DUPLICADO por solape de rangos nacionales,
es_habil y el evento PAR_FERIADO_EDITADO. Cambios frente a esa rama:

- La baja es física (la tabla de dev no tiene columna de estado).
- Un feriado con ciudad es local (PAR-I03, #867): rige en la atención y en los
  vencimientos de las agencias de esa ciudad, sin tocar FechaContable. Como los
  nacionales, solo cambia días posteriores a la fecha contable vigente.
- Registrar, mover o borrar un feriado nacional actualiza FechaContable.EsFeriado e IdFeriado en
  la misma transacción, con el applock de contabilización tomado (el mismo del motor,
  bóveda y el cierre diario) y Contabilidad.fn_FechaModificable para cada día que
  cambia. FECHA_NO_ENCONTRADA solo deja pasar los días posteriores a la fecha
  contable vigente: si el año futuro aún no está en el calendario, el feriado se
  guarda y lo aplicará la generación anual (E4-05). Un día igual o anterior al
  vigente es FECHA_EN_CURSO, tenga o no calendario.
- Las reglas de los CHECK de la tabla se validan antes, con 422 claros.

Como FechaContable.EsDiaContable es una columna calculada a partir de EsFeriado, el
cambio mueve también la regla de fn_IdFechaContable; fn_FechaModificable garantiza que
solo cambian días posteriores al vigente, sin asientos ni operaciones, en un mes
abierto y sin cierre diario.
"""

from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import HTTPException
from pydantic import ConfigDict, Field, StringConstraints
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError

from app.core.api.errors import problema, traducir_error_bd
from app.core.api.schemas import CamelModel
from app.core.security.auth import Usuario
from app.core.security.operador import auditar
from app.modules.contabilidad import repository as contabilidad
from app.modules.organizacion.repository import existe_ciudad
from app.modules.parametros import feriados_repository as repo

_TABLA = "Contabilidad.Feriado"
# Un feriado dura pocos días (Carnaval, dos). El tope acota el recorrido día
# por día del calendario dentro de la transacción.
MAX_DIAS_FERIADO = 15
# Años que acepta el GET (?anio=): un feriado fuera de ese rango no se podría listar
ANIO_MINIMO = 1900
ANIO_MAXIMO = 9999
_DUPLICADO_BD = ("(2627)", "(2601)")

Nombre = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)
]
Motivo = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
IdCiudad = Annotated[int, Field(gt=0, le=2147483647)]


class FeriadoEntrada(CamelModel):
    """Cuerpo del POST. Un traslado lleva la fecha original y su motivo; el rango
    (fechaDesde..fechaHasta) es el descanso efectivo."""

    model_config = ConfigDict(extra="forbid")

    nombre: Nombre
    fecha_desde: date
    fecha_hasta: date
    fecha_original: date | None = None
    motivo_traslado: Motivo | None = None
    # Con ciudad el feriado es local; sin ella, nacional
    id_ciudad: IdCiudad | None = None


class FeriadoParche(CamelModel):
    """Cuerpo del PATCH: solo los campos que cambian. `fechaOriginal` y
    `motivoTraslado` en null quitan el traslado. `idCiudad` pasa un feriado local a otra
    ciudad; no convierte uno nacional en local ni al revés."""

    model_config = ConfigDict(extra="forbid")

    nombre: Nombre | None = None
    fecha_desde: date | None = None
    fecha_hasta: date | None = None
    fecha_original: date | None = None
    motivo_traslado: Motivo | None = None
    id_ciudad: IdCiudad | None = None


class Feriado(CamelModel):
    id_feriado: int
    nombre: str
    fecha_desde: date
    fecha_hasta: date
    fecha_original: date | None
    es_trasladado: bool
    motivo_traslado: str | None
    festiva_nacional: bool
    id_ciudad: int | None


_MENSAJES_CALENDARIO = {
    "FECHA_EN_CURSO": "Solo se cambian días posteriores a la fecha contable vigente.",
    "DIA_CERRADO": "El día contable está cerrado.",
    "PERIODO_CERRADO": "El mes de esa fecha está cerrado.",
    "FECHA_CON_MOVIMIENTOS": "La fecha ya tiene asientos u operaciones registradas.",
}


# ---------------------------------------------------------------------------
# Consultas
# ---------------------------------------------------------------------------


def listar(conn: Connection, anio: int) -> list[dict[str, Any]]:
    """Feriados nacionales y locales cuyo rango toca el año, por fecha."""
    return repo.listar(conn, date(anio, 1, 1), date(anio, 12, 31))


def es_habil(conn: Connection, fecha: date) -> bool | None:
    """Si la fecha es día hábil según el calendario contable (EsDiaContable: ni fin
    de semana ni feriado). None si la fecha no está en el calendario. Sin ciudad: los
    feriados locales no afectan el calendario."""
    return repo.es_dia_contable(conn, fecha)


# ---------------------------------------------------------------------------
# Validaciones previas (los CHECK de la tabla, con 422 claros)
# ---------------------------------------------------------------------------


def _validar(datos: dict[str, Any]) -> None:
    desde, hasta = datos["fecha_desde"], datos["fecha_hasta"]
    if desde.year < ANIO_MINIMO or hasta.year < ANIO_MINIMO:
        # El GET solo lista desde 1900: un feriado anterior no se podría ver
        raise problema(
            422,
            "RANGO_INVALIDO",
            "Las fechas deben estar entre los años 1900 y 9999.",
        )
    if hasta < desde:  # CK_Feriado_Rango
        raise problema(
            422, "RANGO_INVALIDO", "La fecha final no puede ser anterior a la inicial."
        )
    if (hasta - desde).days + 1 > MAX_DIAS_FERIADO:
        raise problema(
            422, "RANGO_DEMASIADO_LARGO", "Un feriado no puede durar más de 15 días."
        )
    original, motivo = datos.get("fecha_original"), datos.get("motivo_traslado")
    if (original is None) != (motivo is None):  # CK_Feriado_Traslado
        raise problema(
            422,
            "TRASLADO_INCOMPLETO",
            "Un traslado requiere la fecha original y el motivo.",
        )
    if original is not None and desde <= original <= hasta:
        raise problema(
            422,
            "TRASLADO_INVALIDO",
            "La fecha original debe quedar fuera del descanso trasladado.",
        )


# ---------------------------------------------------------------------------
# Calendario
# ---------------------------------------------------------------------------


def _rango(desde: date, hasta: date) -> set[date]:
    return {desde + timedelta(days=i) for i in range((hasta - desde).days + 1)}


def _verificar_locales(
    conn: Connection, anterior: dict[str, Any] | None, nuevo: dict[str, Any] | None
) -> None:
    """Un feriado local no está en FechaContable, pero tampoco reescribe el pasado: los
    días que gana o pierde cada ciudad son posteriores a la fecha contable vigente."""
    antes, despues = (
        {(f["id_ciudad"], dia) for dia in _rango(f["fecha_desde"], f["fecha_hasta"])}
        if f
        else set()
        for f in (anterior, nuevo)
    )
    cambian = antes ^ despues
    if not cambian:
        return
    vigente = repo.fecha_contable_vigente(conn)
    if vigente is None or min(dia for _, dia in cambian) <= vigente:
        raise problema(409, "FECHA_EN_CURSO", _MENSAJES_CALENDARIO["FECHA_EN_CURSO"])


def _verificar_modificables(conn: Connection, dias: set[date]) -> None:
    """fn_FechaModificable para cada día que cambia; al primer fallo, 409 con el
    motivo como código.

    FECHA_NO_ENCONTRADA (el año no está en el calendario) solo deja pasar los días
    posteriores a la fecha contable vigente: un año futuro lo aplicará la generación
    anual. Un día igual o anterior al vigente, o cualquiera si no hay fecha vigente,
    es FECHA_EN_CURSO, como en fn_FechaModificable.
    """
    vigente: date | None = None
    vigente_leida = False
    for dia in sorted(dias):
        resultado = contabilidad.fecha_modificable(conn, dia)
        if resultado.modificable:
            continue
        if resultado.motivo == "FECHA_NO_ENCONTRADA":
            if not vigente_leida:
                vigente = repo.fecha_contable_vigente(conn)
                vigente_leida = True
            if vigente is not None and dia > vigente:
                continue
            motivo = "FECHA_EN_CURSO"
        else:
            motivo = resultado.motivo or "FECHA_EN_CURSO"
        raise problema(
            409,
            motivo,
            _MENSAJES_CALENDARIO.get(motivo, "La fecha no se puede cambiar."),
        )


def _sincronizar(
    conn: Connection,
    id_feriado: int,
    anterior: dict[str, Any] | None,
    nuevo: dict[str, Any] | None,
) -> tuple[int, int]:
    """Lleva FechaContable al rango nuevo del feriado; (marcados, desmarcados).

    - Quitar: los días que hoy marca el feriado y quedan fuera del rango nuevo.
    - Agregar: los días del rango nuevo que hoy no son feriado.
    - Un día del rango nuevo marcado por otro feriado es FERIADO_DUPLICADO.
    Solo los días que cambian pasan por fn_FechaModificable; un feriado pasado al
    que solo se le cambia el nombre no toca el calendario.
    """
    actuales = (
        repo.dias_marcados_por(
            conn, id_feriado, anterior["fecha_desde"], anterior["fecha_hasta"]
        )
        if anterior is not None
        else set()
    )
    nuevos = _rango(nuevo["fecha_desde"], nuevo["fecha_hasta"]) if nuevo else set()
    calendario = (
        repo.dias_del_calendario(conn, nuevo["fecha_desde"], nuevo["fecha_hasta"])
        if nuevo
        else {}
    )
    for fila in calendario.values():
        if fila["es_feriado"] and fila["id_feriado"] not in (None, id_feriado):
            raise problema(
                409,
                "FERIADO_DUPLICADO",
                "La fecha efectiva se solapa con otro feriado nacional.",
            )
    rango_anterior = (
        _rango(anterior["fecha_desde"], anterior["fecha_hasta"]) if anterior else set()
    )
    quitar = actuales - nuevos
    # Entra un día del calendario que aún no es feriado, o un día sin calendario que
    # el feriado no cubría (uno que ya cubría no cambia: renombrar no valida días).
    agregar = {
        d
        for d in nuevos
        if (d in calendario and not calendario[d]["es_feriado"])
        or (d not in calendario and d not in rango_anterior)
    }
    # Los días que el feriado deja de cubrir y no están en el calendario también se
    # validan: así un feriado de un día pasado sin calendario no se mueve ni se borra.
    sin_calendario: set[date] = set()
    if anterior is not None:
        sin_calendario = (rango_anterior - nuevos) - repo.dias_del_calendario(
            conn, anterior["fecha_desde"], anterior["fecha_hasta"]
        ).keys()
    _verificar_modificables(conn, quitar | agregar | sin_calendario)
    desmarcados = sum(repo.desmarcar_dia(conn, dia) for dia in sorted(quitar))
    # Se escriben solo los días existentes que cambian: los que agregan el feriado y
    # los que ya eran feriado sin el vínculo (calendario sembrado), que solo ganan
    # IdFeriado sin cambiar EsDiaContable. Un día ya vinculado no se reescribe.
    por_marcar = {
        dia
        for dia in nuevos & calendario.keys()
        if not calendario[dia]["es_feriado"] or calendario[dia]["id_feriado"] is None
    }
    marcados = sum(repo.marcar_dia(conn, dia, id_feriado) for dia in sorted(por_marcar))
    return marcados, desmarcados


# ---------------------------------------------------------------------------
# Escrituras
# ---------------------------------------------------------------------------


def _error_bd(exc: DBAPIError) -> HTTPException:
    """UQ_Feriado_Nombre_Desde (mismo nombre y fecha inicial) es un duplicado."""
    if any(numero in str(exc.orig) for numero in _DUPLICADO_BD):
        return problema(
            409, "FERIADO_DUPLICADO", "Ya existe un feriado con ese nombre y fecha."
        )
    return traducir_error_bd(exc)


def _bloquear(conn: Connection, id_feriado: int) -> dict[str, Any]:
    fila = repo.bloquear(conn, id_feriado)
    if fila is None:
        raise problema(404, "FERIADO_NO_ENCONTRADO", "El feriado no existe.")
    return fila


def _verificar_ambito(
    conn: Connection,
    datos: dict[str, Any],
    id_feriado: int | None = None,
    anterior: dict[str, Any] | None = None,
) -> None:
    """La ciudad existe, el ámbito no cambia y no hay solape con otro feriado del mismo
    ámbito. Un feriado local sí puede coincidir con uno nacional."""
    ciudad = datos["id_ciudad"]
    if anterior is not None and (ciudad is None) != (anterior["id_ciudad"] is None):
        raise problema(
            422,
            "FERIADO_AMBITO_INMUTABLE",
            "Un feriado no pasa de nacional a local. Elimínelo y registre otro.",
        )
    desde, hasta = datos["fecha_desde"], datos["fecha_hasta"]
    if ciudad is None:
        if repo.hay_solape_nacional(conn, desde, hasta, id_feriado):
            raise problema(
                409,
                "FERIADO_DUPLICADO",
                "La fecha efectiva se solapa con otro feriado nacional.",
            )
        return
    if not existe_ciudad(conn, ciudad):
        raise problema(422, "CIUDAD_NO_ENCONTRADA", "La ciudad no existe.")
    if repo.hay_solape_local(conn, ciudad, desde, hasta, id_feriado):
        raise problema(
            409,
            "FERIADO_DUPLICADO",
            "La fecha efectiva se solapa con otro feriado de la misma ciudad.",
        )


def _aplicar_calendario(
    conn: Connection,
    id_feriado: int,
    anterior: dict[str, Any] | None,
    nuevo: dict[str, Any] | None,
) -> tuple[int, int]:
    """(marcados, desmarcados) en FechaContable; un feriado local no la toca."""
    if (nuevo or anterior or {}).get("id_ciudad") is not None:
        _verificar_locales(conn, anterior, nuevo)
        return 0, 0
    return _sincronizar(conn, id_feriado, anterior, nuevo)


def _campos(fila: dict[str, Any]) -> dict[str, Any]:
    return {
        k: fila.get(k)
        for k in (
            "nombre",
            "fecha_desde",
            "fecha_hasta",
            "fecha_original",
            "motivo_traslado",
            "id_ciudad",
        )
    }


def _respuesta(id_feriado: int, datos: dict[str, Any]) -> dict[str, Any]:
    return {
        "id_feriado": id_feriado,
        **_campos(datos),
        "es_trasladado": datos.get("fecha_original") is not None,
        "festiva_nacional": datos["id_ciudad"] is None,
    }


def _json(datos: dict[str, Any] | None) -> dict[str, Any] | None:
    if datos is None:
        return None
    return {
        k: (v.isoformat() if isinstance(v, date) else v)
        for k, v in _campos(datos).items()
    }


def crear(
    conn: Connection, usuario: Usuario, actor: int, ip: str, entrada: FeriadoEntrada
) -> dict[str, Any]:
    """Registra un feriado; si es nacional, marca sus días en el calendario; 201."""
    datos = entrada.model_dump()
    _validar(datos)
    with auditar("PAR_FERIADO_EDITADO", _TABLA, usuario, ip, "accion=alta") as auditado:
        try:
            with conn.begin():
                contabilidad.bloquear_contabilizacion(conn)
                _verificar_ambito(conn, datos)
                id_feriado = repo.insertar(conn, {**_campos(datos), "actor": actor})
                marcados, _ = _aplicar_calendario(conn, id_feriado, None, datos)
                auditado.id_registro = str(id_feriado)
                auditado.detalle = f"dias_marcados={marcados}"
                auditado.confirmar(
                    conn, cambios={"antes": None, "despues": _json(datos)}
                )
        except DBAPIError as exc:
            raise _error_bd(exc) from None
    return _respuesta(id_feriado, datos)


def editar(
    conn: Connection,
    usuario: Usuario,
    ip: str,
    id_feriado: int,
    parche: FeriadoParche,
) -> dict[str, Any]:
    """Cambia un feriado; si es nacional y cambian sus fechas, mueve el calendario."""
    cambios = parche.model_dump(exclude_unset=True)
    if not cambios:
        raise problema(422, "CAMBIO_VACIO", "Indique los campos por actualizar.")
    with auditar(
        "PAR_FERIADO_EDITADO",
        _TABLA,
        usuario,
        ip,
        "accion=edicion",
        id_registro=str(id_feriado),
    ) as auditado:
        try:
            with conn.begin():
                contabilidad.bloquear_contabilizacion(conn)
                anterior = _bloquear(conn, id_feriado)
                datos = {**_campos(anterior), **cambios}
                _validar(datos)
                _verificar_ambito(conn, datos, id_feriado, anterior)
                repo.actualizar(conn, id_feriado, datos)
                marcados, desmarcados = _aplicar_calendario(
                    conn, id_feriado, anterior, datos
                )
                auditado.detalle = (
                    f"dias_marcados={marcados} dias_desmarcados={desmarcados}"
                )
                auditado.confirmar(
                    conn, cambios={"antes": _json(anterior), "despues": _json(datos)}
                )
        except DBAPIError as exc:
            raise _error_bd(exc) from None
    return _respuesta(id_feriado, datos)


def eliminar(conn: Connection, usuario: Usuario, ip: str, id_feriado: int) -> None:
    """Borra un feriado: si es nacional, primero desmarca sus días (FK de
    FechaContable) y luego la fila; 204."""
    with auditar(
        "PAR_FERIADO_EDITADO",
        _TABLA,
        usuario,
        ip,
        "accion=baja",
        id_registro=str(id_feriado),
    ) as auditado:
        try:
            with conn.begin():
                contabilidad.bloquear_contabilizacion(conn)
                anterior = _bloquear(conn, id_feriado)
                _, desmarcados = _aplicar_calendario(conn, id_feriado, anterior, None)
                if repo.eliminar(conn, id_feriado) != 1:
                    raise problema(
                        404, "FERIADO_NO_ENCONTRADO", "El feriado no existe."
                    )
                auditado.detalle = f"dias_desmarcados={desmarcados}"
                auditado.confirmar(
                    conn, cambios={"antes": _json(anterior), "despues": None}
                )
        except DBAPIError as exc:
            raise _error_bd(exc) from None
