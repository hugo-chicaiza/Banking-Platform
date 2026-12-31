"""Versiones aprobadas de la configuración de crédito por fecha contable."""

import hashlib
import json
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from decimal import Decimal
from itertools import combinations
from typing import Any, cast

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import Connection, bindparam, text

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.contabilidad.service import obtener_fecha_contable_actual
from app.modules.creditos.configuracion_schemas import (
    MODELOS,
    POR_SUBPRODUCTO,
    Aprobador,
    Banda,
    CambioConfiguracion,
    Categoria,
    Clase,
    Condiciones,
    Escalamiento,
    Fila,
    Nivel,
    Recargo,
    Rubro,
    SeguroConfigurado,
    Tasa,
)
from app.modules.parametros import general

CODIGO = "CRE-CONFIGURACION"
TIPO_OBJETIVO = "ConfiguracionCredito"
PERMISO = "prd-condicion"
MODULO_POLITICA = "Creditos"


def fecha_contable(conn: Connection) -> date:
    return cast(date, obtener_fecha_contable_actual(conn)["fecha"])


def alcance(conn: Connection, clase: Clase, id_: int) -> dict[str, Any]:
    if clase == "aprobadores" and id_ != 0:
        raise problema(
            422, "ALCANCE_INVALIDO", "Los aprobadores rigen para toda la cooperativa."
        )
    if clase in POR_SUBPRODUCTO:
        fila = (
            conn.execute(
                text("""
                SELECT p.IdTipoCredito, t.CodigoTipoCredito, t.Subsegmento
                FROM ProductosFinancieros.SubProducto s
                JOIN ProductosFinancieros.Producto p ON p.IdProducto=s.IdProducto
                JOIN Credito.TipoCredito t ON t.IdTipoCredito=p.IdTipoCredito
                WHERE s.IdSubProducto=:id AND s.EstadoSubProducto<>'Retirado'
            """),
                {"id": id_},
            )
            .mappings()
            .first()
        )
    elif id_ == 0:
        return {}
    else:
        fila = (
            conn.execute(
                text("""
                SELECT IdTipoCredito, CodigoTipoCredito, Subsegmento
                FROM Credito.TipoCredito WHERE IdTipoCredito=:id
            """),
                {"id": id_},
            )
            .mappings()
            .first()
        )
    if fila is None:
        raise problema(
            404, "ALCANCE_NO_ENCONTRADO", "El modelo o tipo de crédito no existe."
        )
    return dict(fila)


def versiones(
    conn: Connection, clase: Clase, id_: int, *, bloquear: bool = False
) -> list[dict[str, Any]]:
    consulta = (
        text("""
            SELECT * FROM Credito.Configuracion WITH (UPDLOCK,HOLDLOCK)
            WHERE Clase=:clase AND Alcance=:id ORDER BY VigenciaDesde DESC
        """)
        if bloquear
        else text("""
            SELECT * FROM Credito.Configuracion
            WHERE Clase=:clase AND Alcance=:id ORDER BY VigenciaDesde DESC
        """)
    )
    return [
        dict(fila)
        for fila in conn.execute(consulta, {"clase": clase, "id": id_}).mappings()
    ]


def vigente(
    conn: Connection,
    clase: Clase,
    id_: int,
    fecha: date,
    *,
    solo_confirmadas: bool = False,
) -> list[dict[str, Any]] | None:
    contenido = conn.execute(
        text("""
            SELECT Filas FROM Credito.fn_ConfiguracionVigente(:clase,:id,:fecha)
            WHERE :confirmadas=0 OR PorConfirmar=0
        """),
        {"clase": clase, "id": id_, "fecha": fecha, "confirmadas": solo_confirmadas},
    ).scalar_one_or_none()
    return json.loads(contenido) if contenido is not None else None


def _rangos(
    filas: Iterable[Fila],
    intervalo: Callable[[Any], tuple[Any, Any]],
    grupo: Callable[[Any], Any] = lambda _: None,
) -> None:
    ordenados = [(grupo(fila), *intervalo(fila)) for fila in filas]
    for _, desde, hasta in ordenados:
        if hasta is not None and hasta < desde:
            raise problema(
                422, "RANGO_INVALIDO", "El fin de un rango precede a su inicio."
            )
    for (grupo_a, desde_a, hasta_a), (grupo_b, desde_b, hasta_b) in combinations(
        ordenados, 2
    ):
        if (
            grupo_a == grupo_b
            and (hasta_a is None or desde_b <= hasta_a)
            and (hasta_b is None or desde_a <= hasta_b)
        ):
            raise problema(
                422, "RANGOS_SOLAPADOS", "Hay dos filas que cubren el mismo rango."
            )


def _sin_huecos(niveles: list[Nivel]) -> None:
    """Un monto sin banda dejaría solicitudes que nadie puede resolver."""
    siguiente: Decimal | None = Decimal(0)
    for fila in sorted(niveles, key=lambda n: n.monto_desde):
        if siguiente is None or fila.monto_desde > siguiente:
            raise problema(
                422,
                "HUECO_EN_NIVELES",
                "Los niveles deben cubrir todos los montos desde cero.",
            )
        siguiente = (
            None if fila.monto_hasta is None else fila.monto_hasta + Decimal("0.01")
        )


def validar_filas(clase: Clase, entradas: list[dict[str, object]]) -> list[Fila]:
    try:
        filas = [MODELOS[clase].model_validate(fila) for fila in entradas]
    except ValidationError as error:
        campo = ".".join(map(str, error.errors()[0]["loc"]))
        raise problema(
            422, "FILA_INVALIDA", f"Revise el campo {campo or 'de la fila'}."
        ) from None
    if clase == "tasas":
        tasas = cast(list[Tasa], filas)
        if any(t.plazo_minimo_meses > t.plazo_maximo_meses for t in tasas):
            raise problema(422, "PLAZO_INVALIDO", "El plazo mínimo supera al máximo.")
        for tasa in tasas:
            if tasa.monto_maximo is not None and tasa.monto_minimo > tasa.monto_maximo:
                raise problema(
                    422, "RANGO_INVALIDO", "El monto mínimo supera al máximo."
                )
        for a, b in combinations(tasas, 2):
            if (
                a.plazo_minimo_meses <= b.plazo_maximo_meses
                and b.plazo_minimo_meses <= a.plazo_maximo_meses
                and (a.monto_maximo is None or b.monto_minimo <= a.monto_maximo)
                and (b.monto_maximo is None or a.monto_minimo <= b.monto_maximo)
            ):
                raise problema(
                    422, "TASAS_SOLAPADAS", "Dos tasas se solapan en monto y plazo."
                )
    elif clase == "condiciones":
        condiciones = cast(list[Condiciones], filas)
        if len(condiciones) != 1:
            raise problema(
                422,
                "CONDICIONES_INVALIDAS",
                "Ingrese un único conjunto de condiciones.",
            )
        datos = condiciones[0]
        if datos.plazo_minimo_meses > datos.plazo_maximo_meses:
            raise problema(422, "PLAZO_INVALIDO", "El plazo mínimo supera al máximo.")
        if len(set(datos.sistemas_amortizacion)) != len(datos.sistemas_amortizacion):
            raise problema(
                422, "SISTEMA_DUPLICADO", "No repita un sistema de amortización."
            )
    elif clase == "niveles":
        _rangos(cast(list[Nivel], filas), lambda f: (f.monto_desde, f.monto_hasta))
        _sin_huecos(cast(list[Nivel], filas))
    elif clase == "escalamientos":
        criterios = [
            (f.criterio, f.id_agencia) for f in cast(list[Escalamiento], filas)
        ]
        if len(set(criterios)) != len(criterios):
            raise problema(422, "CRITERIO_DUPLICADO", "No repita un criterio.")
    elif clase == "aprobadores":
        personas = [f.id_usuario for f in cast(list[Aprobador], filas)]
        if len(set(personas)) != len(personas):
            raise problema(422, "APROBADOR_DUPLICADO", "No repita una persona.")
    elif clase in {"categorias", "recargos", "bandas"}:
        dias = cast(list[Categoria | Recargo | Banda], filas)
        _rangos(
            dias,
            lambda f: (f.dias_desde, f.dias_hasta),
            lambda f: f.estado_cartera if isinstance(f, Banda) else None,
        )
    elif clase == "seguros":
        seguros = cast(list[SeguroConfigurado], filas)
        sin_rango = [
            f.codigo for f in seguros if not f.monto_desde and f.monto_hasta is None
        ]
        if len(sin_rango) != len(set(sin_rango)):
            raise problema(422, "RUBRO_DUPLICADO", "No repita el código de un rubro.")
        _rangos(
            seguros,
            lambda fila: (fila.monto_desde or Decimal(0), fila.monto_hasta),
            lambda fila: fila.codigo,
        )
    else:
        rubros = cast(list[Rubro], filas)
        if len({r.codigo for r in rubros}) != len(rubros):
            raise problema(422, "RUBRO_DUPLICADO", "No repita el código de un rubro.")
        if clase == "impuestos" and any(not r.obligatorio for r in rubros):
            raise problema(
                422, "IMPUESTO_OBLIGATORIO", "El impuesto debe ser obligatorio."
            )
    return filas


def _tope(conn: Connection, tipo: dict[str, Any], fecha: date) -> Decimal:
    for codigo in dict.fromkeys((tipo["Subsegmento"], tipo["CodigoTipoCredito"])):
        if not codigo:
            continue
        try:
            valor = general.valor(conn, f"CRE_TASA_MAXIMA_{codigo}", fecha)
        except HTTPException as error:
            if error.status_code != 404:
                raise
        else:
            if isinstance(valor, (int, Decimal)) and not isinstance(valor, bool):
                return Decimal(valor)
    raise problema(
        422, "TASA_MAXIMA_NO_CONFIGURADA", "Configure el tope vigente del segmento."
    )


def validar_tasas(
    conn: Connection, tipo: dict[str, Any], tasas: list[Tasa], fecha: date
) -> None:
    if tasas:
        tope = _tope(conn, tipo, fecha)
        if any(t.tasa_nominal_anual * 100 > tope for t in tasas):
            raise problema(
                422, "TASA_SUPERA_TOPE", "La tasa supera el tope vigente del segmento."
            )


def validar_tasa_vigente(
    conn: Connection, id_sub: int | None, tasa: dict[str, Any], fecha: date
) -> None:
    if id_sub is not None and tasa.get("configurada"):
        tipo = alcance(conn, "tasas", id_sub)
        if tasa["tasa_nominal_anual"] * 100 > _tope(conn, tipo, fecha):
            raise problema(
                422, "TASA_SUPERA_TOPE", "La tasa supera el tope vigente del segmento."
            )


def _validar_cuentas(conn: Connection, filas: list[Rubro]) -> None:
    ids = {r.id_cuenta_contable for r in filas}
    for id_ in ids:
        if (
            conn.execute(
                text(
                    "SELECT 1 FROM Contabilidad.CuentasContables WHERE IdCuentaContable=:id"
                ),
                {"id": id_},
            ).scalar()
            is None
        ):
            raise problema(
                422,
                "CUENTA_CONTABLE_NO_ENCONTRADA",
                "La cuenta contable del rubro no existe.",
            )


def _validar_aprobadores(filas: list[Aprobador]) -> None:
    usuarios = [f.id_usuario for f in filas]
    if not usuarios:
        return
    with get_engine("seguridad").connect() as seguridad:
        activos = set(
            seguridad.execute(
                text("""
                    SELECT UsuarioID FROM Organizacion.Usuarios
                    WHERE Estado='Activo' AND UsuarioID IN :usuarios
                """).bindparams(bindparam("usuarios", expanding=True)),
                {"usuarios": usuarios},
            ).scalars()
        )
    if activos != set(usuarios):
        raise problema(
            422, "APROBADOR_NO_VALIDO", "Hay una persona que no existe o está inactiva."
        )


def _validar_agencias(conn: Connection, filas: list[Escalamiento]) -> None:
    agencias = {f.id_agencia for f in filas if f.id_agencia is not None}
    if not agencias:
        return
    existentes = set(
        conn.execute(
            text("""
                SELECT IdAgencia FROM Organizacion.Agencia WHERE IdAgencia IN :agencias
            """).bindparams(bindparam("agencias", expanding=True)),
            {"agencias": sorted(agencias)},
        ).scalars()
    )
    if existentes != agencias:
        raise problema(422, "AGENCIA_NO_ENCONTRADA", "La agencia no existe.")


def _objetivo(objetivo: Objetivo) -> tuple[Clase, int]:
    clase, _, id_ = objetivo.id.partition(":")
    if (
        objetivo.tipo != TIPO_OBJETIVO
        or objetivo.agencia is not None
        or clase not in MODELOS
        or not id_.isascii()
        or not id_.isdecimal()
        or not 0 <= int(id_) <= 2147483647
    ):
        raise problema(
            422, "OBJETIVO_INVALIDO", "El alcance de configuración no es válido."
        )
    return cast(Clase, clase), int(id_)


def publicar(fila: dict[str, Any]) -> dict[str, Any]:
    return {
        "idConfiguracion": fila["IdConfiguracion"],
        "vigenciaDesde": fila["VigenciaDesde"].isoformat(),
        "vigenciaHasta": fila["VigenciaHasta"].isoformat()
        if fila["VigenciaHasta"]
        else None,
        "porConfirmar": fila["PorConfirmar"],
        "creadoPor": fila["CreadoPor"],
        "idSolicitud": fila["IdSolicitud"],
        "filas": json.loads(fila["Filas"]),
    }


class Programador:
    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        clase, id_ = _objetivo(objetivo)
        datos = [publicar(v) for v in versiones(conn, clase, id_, bloquear=True)]
        return hashlib.sha256(json.dumps(datos, sort_keys=True).encode()).hexdigest()

    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict[str, Any], hoy: date
    ) -> Plan:
        clase, id_ = _objetivo(objetivo)
        tipo = alcance(conn, clase, id_)
        datos = CambioConfiguracion.model_validate(contenido)
        filas = validar_filas(clase, datos.filas)
        fecha = fecha_contable(conn)
        if datos.vigencia_desde < fecha:
            raise problema(
                422,
                "VIGENCIA_PASADA",
                "La vigencia no puede iniciar antes de la fecha contable.",
            )
        anteriores = versiones(conn, clase, id_, bloquear=True)
        if anteriores and anteriores[0]["VigenciaDesde"] >= datos.vigencia_desde:
            raise problema(
                422,
                "VIGENCIA_SOLAPADA",
                "Ya existe una configuración con inicio igual o posterior.",
            )
        if clase == "tasas":
            validar_tasas(conn, tipo, cast(list[Tasa], filas), datos.vigencia_desde)
        if clase in {"seguros", "impuestos"}:
            _validar_cuentas(conn, cast(list[Rubro], filas))
        if clase == "aprobadores":
            _validar_aprobadores(cast(list[Aprobador], filas))
        if clase == "escalamientos":
            _validar_agencias(conn, cast(list[Escalamiento], filas))
        cambio = {
            **datos.model_dump(mode="json", by_alias=True, exclude={"filas"}),
            "filas": [f.model_dump(mode="json", by_alias=True) for f in filas],
        }
        heredada = vigente(conn, clase, id_, datos.vigencia_desde)
        antes = publicar(anteriores[0]) if anteriores else {"filas": heredada}
        return Plan(cambio, antes, cambio, self.version(conn, objetivo))

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict[str, Any],
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        clase, id_ = _objetivo(objetivo)
        plan = self.preparar(conn, objetivo, contenido, fecha_contable(conn))
        desde = date.fromisoformat(plan.contenido["vigenciaDesde"])
        params = {
            "clase": clase,
            "id": id_,
            "desde": desde,
            "hasta": desde - timedelta(days=1),
            "filas": json.dumps(plan.contenido["filas"], ensure_ascii=False),
            "solicitud": id_solicitud,
            "actor": solicitante,
        }
        conn.execute(
            text("""
                UPDATE Credito.Configuracion SET VigenciaHasta=:hasta
                WHERE Clase=:clase AND Alcance=:id AND VigenciaHasta IS NULL
            """),
            params,
        )
        conn.execute(
            text("""
                INSERT Credito.Configuracion
                    (Clase,Alcance,VigenciaDesde,Filas,PorConfirmar,IdSolicitud,CreadoPor)
                VALUES (:clase,:id,:desde,:filas,0,:solicitud,:actor)
            """),
            params,
        )


OPERACION = Operacion(
    CODIGO,
    TIPO_OBJETIVO,
    "cooperativa",
    frozenset({"ADMIN"}),
    "productos:aprobar",
    Programador(),
    tabla_auditada="Credito.Configuracion",
    evento_ejecucion="CRE_CONFIGURACION_PROGRAMADA",
    solicitud_directa=False,
    permiso_ejecucion=PERMISO,
)
