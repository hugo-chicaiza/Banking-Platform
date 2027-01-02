"""Límites de operación y de retiro compartidos, sujetos a doble aprobación."""

import hashlib
import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Self

from pydantic import (
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, ValidarDecimal
from app.core.config.settings import get_settings
from app.core.database.entidad import declarar_recurso
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan

_Id = Annotated[int, Field(gt=0, le=2147483647)]
_Monto = Annotated[
    Decimal, Field(gt=0, max_digits=18, decimal_places=2), ValidarDecimal
]


class LimiteEntrada(CamelModel):
    model_config = ConfigDict(extra="forbid")

    codigo_tipo_transaccion: Annotated[
        str, StringConstraints(min_length=1, max_length=30)
    ]
    id_canal: _Id | None
    id_cliente_limite: _Id | None = None
    grupo_id: _Id | None = None
    id_agencia: Annotated[str, StringConstraints(pattern=r"^[0-9]{3}$")] | None = None
    monto_requiere_aprobacion: _Monto | None = None
    monto_maximo_operacion: _Monto | None = None
    monto_maximo_diario: _Monto | None = None
    vigencia_desde: date
    vigencia_hasta: date | None = None

    @model_validator(mode="after")
    def validar(self) -> Self:
        if self.id_canal is None and (
            self.codigo_tipo_transaccion != "Retiro"
            or self.grupo_id is not None
            or self.id_agencia is not None
            or self.monto_maximo_diario is None
            or self.monto_maximo_operacion is not None
            or self.monto_requiere_aprobacion is not None
        ):
            raise ValueError(
                "El límite compartido requiere solo un máximo diario de retiro."
            )
        if self.id_canal is not None and self.id_cliente_limite is not None:
            raise ValueError("El límite por persona se aplica a todos los canales.")
        if (
            self.vigencia_hasta is not None
            and self.vigencia_hasta < self.vigencia_desde
        ):
            raise ValueError("La vigencia final precede a la inicial.")
        if (
            self.monto_requiere_aprobacion is not None
            and self.monto_maximo_operacion is not None
            and self.monto_requiere_aprobacion > self.monto_maximo_operacion
        ):
            raise ValueError("El umbral de aprobacion supera el maximo por operacion.")
        if all(
            monto is None
            for monto in (
                self.monto_requiere_aprobacion,
                self.monto_maximo_operacion,
                self.monto_maximo_diario,
            )
        ):
            raise ValueError("Debe definir al menos un limite.")
        return self


class LimiteParche(CamelModel):
    model_config = ConfigDict(extra="forbid")

    monto_requiere_aprobacion: _Monto | None = None
    monto_maximo_operacion: _Monto | None = None
    monto_maximo_diario: _Monto | None = None
    vigencia_desde: date | None = None
    vigencia_hasta: date | None = None


class Limite(LimiteEntrada):
    id_limite_operacion: int
    estado: str


class Propuesta(CamelModel):
    model_config = ConfigDict(extra="forbid")
    id_limite: _Id | None = None
    version_fila: str | None = None
    datos: LimiteEntrada


_SELECT = """
SELECT IdLimiteOperacion AS id_limite_operacion, CodigoTipoTransaccion AS codigo_tipo_transaccion,
       IdCanal AS id_canal, IdClienteLimite AS id_cliente_limite,
       GrupoID AS grupo_id, IdAgencia AS id_agencia,
       MontoRequiereAprobacion AS monto_requiere_aprobacion,
       MontoMaximoOperacion AS monto_maximo_operacion, MontoMaximoDiario AS monto_maximo_diario,
       VigenciaDesde AS vigencia_desde, VigenciaHasta AS vigencia_hasta, Estado AS estado
FROM Parametros.LimiteOperacion
"""


def _bloquear(conn: Connection, recurso: str) -> None:
    """Serializa los cambios de límites dentro de la transacción del llamador."""
    resultado = conn.execute(
        text(f"""
        {declarar_recurso(":recurso")}
        DECLARE @r int;
        EXEC @r=sys.sp_getapplock @Resource=@recurso, @LockMode='Exclusive',
             @LockOwner='Transaction', @LockTimeout=5000;
        SELECT @r;
    """),
        {"recurso": recurso},
    ).scalar_one()
    if resultado < 0:
        raise problema(409, "PARAMETRO_OCUPADO", "Intente nuevamente el cambio.")


class GrupoLimite(CamelModel):
    """Grupo que acepta `grupoId`: los roles de WorkOS que lo tienen en E111_GRUPOS_WORKOS."""

    grupo_id: int
    roles: list[str]


def grupos_configurados() -> list[GrupoLimite]:
    """Los grupos válidos para `grupoId`, con sus roles; vacío si el ajuste no tiene ninguno.

    Es el mismo mapeo con el que se valida la propuesta (GRUPO_NO_CONFIGURADO) y con el
    que Caja traduce los roles efectivos; no expone usuarios ni datos personales."""
    por_grupo: dict[int, list[str]] = {}
    for rol, grupo in get_settings().e111_grupos_workos.items():
        por_grupo.setdefault(grupo, []).append(rol)
    return [
        GrupoLimite(grupo_id=grupo, roles=sorted(roles))
        for grupo, roles in sorted(por_grupo.items())
    ]


def grupos_autorizados(roles: tuple[str, ...]) -> tuple[int, ...]:
    asignaciones = get_settings().e111_grupos_workos
    return tuple(sorted({asignaciones[rol] for rol in roles if rol in asignaciones}))


def listar(conn: Connection, agencia: str | None) -> list[Limite]:
    filas = conn.execute(
        text(
            _SELECT
            + """
        WHERE :agencia IS NULL OR IdAgencia=:agencia OR IdAgencia IS NULL
        ORDER BY CodigoTipoTransaccion, IdCanal, VigenciaDesde, IdLimiteOperacion
    """
        ),
        {"agencia": agencia},
    ).mappings()
    return [Limite.model_validate(dict(fila)) for fila in filas]


def proponer_parche(
    conn: Connection, id_limite: int, parche: LimiteParche
) -> Propuesta:
    if not parche.model_fields_set:
        raise problema(422, "CAMBIO_INVALIDO", "Indique los campos por actualizar.")
    fila = (
        conn.execute(text(_SELECT + " WHERE IdLimiteOperacion=:id"), {"id": id_limite})
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "LIMITE_NO_ENCONTRADO", "El límite no existe.")
    anterior = Limite.model_validate(dict(fila))
    base = anterior.model_dump(exclude={"id_limite_operacion", "estado"})
    try:
        datos = LimiteEntrada.model_validate(
            {**base, **parche.model_dump(exclude_unset=True)}
        )
    except ValidationError:
        raise problema(
            422, "CONTENIDO_INVALIDO", "El cambio produce un límite inválido."
        ) from None
    return Propuesta(
        id_limite=id_limite, version_fila=_version([anterior]), datos=datos
    )


def objetivo_de(propuesta: Propuesta) -> Objetivo:
    d = propuesta.datos
    alcance = [
        d.codigo_tipo_transaccion.casefold(),
        d.id_canal,
        d.grupo_id,
        d.id_agencia,
    ]
    if d.id_canal is None:
        alcance.append(d.id_cliente_limite)
    codigo = hashlib.sha256(json.dumps(alcance).encode()).hexdigest()[:48]
    return Objetivo("LimiteOperacion", codigo, d.id_agencia)


def _estado(conn: Connection, objetivo: Objetivo) -> list[Limite]:
    _bloquear(conn, "Parametros.LimiteOperacion")
    return [
        limite
        for limite in listar(conn, objetivo.agencia)
        if objetivo_de(Propuesta(datos=limite)).id == objetivo.id
    ]


def _version(filas: list[Limite]) -> str:
    datos = [fila.model_dump(mode="json") for fila in filas]
    for fila in datos:
        if fila["id_cliente_limite"] is None:
            del fila["id_cliente_limite"]
    return hashlib.sha256(json.dumps(datos, sort_keys=True).encode()).hexdigest()


def _validar(
    conn: Connection,
    objetivo: Objetivo,
    contenido: dict,
    filas: list[Limite],
    hoy: date,
) -> tuple[Propuesta, Limite | None]:
    try:
        propuesta = Propuesta.model_validate(contenido)
    except ValidationError:
        raise problema(
            422, "CONTENIDO_INVALIDO", "El limite operativo no es valido."
        ) from None
    d = propuesta.datos
    if objetivo != objetivo_de(propuesta):
        raise problema(422, "OBJETIVO_INVALIDO", "El alcance del limite no coincide.")
    if (
        d.grupo_id is not None
        and d.grupo_id not in get_settings().e111_grupos_workos.values()
    ):
        raise problema(
            422,
            "GRUPO_NO_CONFIGURADO",
            "El grupo no tiene un vinculo WorkOS autorizado.",
        )
    if not conn.execute(
        text("""
        SELECT 1 WHERE EXISTS (SELECT 1 FROM Transacciones.TipoTransaccion WHERE CodigoTipo=:tipo)
          AND (:canal IS NULL OR EXISTS (SELECT 1 FROM Canal.Canal WHERE IdCanal=:canal))
          AND (:cliente IS NULL OR EXISTS (
              SELECT 1 FROM Clientes.Cliente WHERE IdCliente=:cliente))
          AND (:agencia IS NULL OR EXISTS (
              SELECT 1 FROM Organizacion.Agencia WHERE IdAgencia=:agencia AND Estado='A'))
    """),
        {
            "tipo": d.codigo_tipo_transaccion,
            "canal": d.id_canal,
            "cliente": d.id_cliente_limite,
            "agencia": d.id_agencia,
        },
    ).scalar():
        raise problema(
            422, "REFERENCIA_NO_VALIDA", "Tipo, canal, cliente o agencia no válido."
        )
    anterior = next(
        (f for f in filas if f.id_limite_operacion == propuesta.id_limite), None
    )
    if propuesta.id_limite is not None and anterior is None:
        raise problema(
            404, "LIMITE_NO_ENCONTRADO", "El limite no existe en este alcance."
        )
    if anterior and propuesta.version_fila != _version([anterior]):
        raise problema(
            409, "LIMITE_MODIFICADO", "El límite cambió. Actualice la consulta."
        )
    if d.vigencia_desde < hoy or (
        anterior
        and (anterior.estado != "A" or (anterior.vigencia_hasta or date.max) < hoy)
    ):
        raise problema(422, "VIGENCIA_PASADA", "La vigencia no admite modificaciones.")
    if (
        anterior
        and anterior.vigencia_desde <= hoy
        and not (hoy < d.vigencia_desde <= (anterior.vigencia_hasta or date.max))
    ):
        raise problema(
            422,
            "VIGENCIA_NUEVA_REQUERIDA",
            "La sustitución de un límite vigente requiere una fecha futura dentro de su vigencia.",
        )
    for fila in filas:
        if (
            fila.estado == "A"
            and fila.id_limite_operacion != propuesta.id_limite
            and fila.vigencia_desde <= (d.vigencia_hasta or date.max)
            and d.vigencia_desde <= (fila.vigencia_hasta or date.max)
        ):
            raise problema(
                422, "VIGENCIA_SOLAPADA", "La vigencia se solapa para el mismo alcance."
            )
    return propuesta, anterior


class ManejadorLimite:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict, hoy: date
    ) -> Plan:
        filas = _estado(conn, objetivo)
        propuesta, anterior = _validar(conn, objetivo, contenido, filas, hoy)
        antes = anterior.model_dump(mode="json") if anterior else {}
        return Plan(
            propuesta.model_dump(mode="json"),
            antes,
            propuesta.datos.model_dump(mode="json"),
            _version(filas),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return _version(_estado(conn, objetivo))

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict,
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        from app.modules.parametros.service import hoy

        fecha = hoy()
        propuesta, anterior = _validar(
            conn, objetivo, contenido, _estado(conn, objetivo), fecha
        )
        params = {
            **propuesta.datos.model_dump(),
            "id": propuesta.id_limite,
            "solicitud": id_solicitud,
        }
        reemplaza = anterior is not None and anterior.vigencia_desde <= fecha
        if reemplaza:
            conn.execute(
                text(
                    "UPDATE Parametros.LimiteOperacion SET VigenciaHasta=:hasta WHERE IdLimiteOperacion=:id"
                ),
                {
                    "hasta": propuesta.datos.vigencia_desde - timedelta(days=1),
                    "id": propuesta.id_limite,
                },
            )
        if propuesta.id_limite is None or reemplaza:
            conn.execute(
                text("""
                INSERT Parametros.LimiteOperacion
                    (CodigoTipoTransaccion,IdCanal,IdClienteLimite,GrupoID,IdAgencia,MontoRequiereAprobacion,
                     MontoMaximoOperacion,MontoMaximoDiario,VigenciaDesde,VigenciaHasta,IdSolicitud)
                VALUES (:codigo_tipo_transaccion,:id_canal,:id_cliente_limite,:grupo_id,:id_agencia,:monto_requiere_aprobacion,
                        :monto_maximo_operacion,:monto_maximo_diario,:vigencia_desde,:vigencia_hasta,:solicitud)
            """),
                params,
            )
        else:
            conn.execute(
                text("""
                UPDATE Parametros.LimiteOperacion
                SET MontoRequiereAprobacion=:monto_requiere_aprobacion,MontoMaximoOperacion=:monto_maximo_operacion,
                    MontoMaximoDiario=:monto_maximo_diario,VigenciaDesde=:vigencia_desde,
                    VigenciaHasta=:vigencia_hasta,IdSolicitud=:solicitud
                WHERE IdLimiteOperacion=:id
            """),
                params,
            )


OPERACION = Operacion(
    "PAR-EDITAR",
    "LimiteOperacion",
    "cooperativa",
    frozenset({"ADMIN"}),
    "parametros:aprobar",
    ManejadorLimite(),
    tabla_auditada="Parametros.LimiteOperacion",
    evento_ejecucion="PAR_LIMITE_REGISTRADO",
    solicitud_directa=False,
    exigir_vinculo_original=True,
)
