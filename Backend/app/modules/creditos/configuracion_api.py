from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy import Connection, text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.schemas import CamelModel
from app.core.database.db import cooperativa
from app.core.security.auth import UsuarioActual, require_permiso, require_roles
from app.modules.aprobaciones import router as apr
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.aprobaciones.registro import Objetivo
from app.modules.creditos import configuracion as c
from app.modules.creditos import niveles, repository
from app.modules.creditos.configuracion_schemas import (
    POR_SUBPRODUCTO,
    CambioConfiguracion,
    CambioPolitica,
    Clase,
    Configuracion,
    Criterio,
    Organo,
    Politica,
)
from app.modules.parametros import general

router = APIRouter(
    prefix="/creditos",
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
)
Db = Annotated[Connection, Depends(cooperativa)]
Alcance = Annotated[int, Query(ge=0, le=2147483647)]
Clave = Annotated[str, Path(pattern=r"^[A-Z0-9_]{1,56}$")]
LECTURA = [Depends(require_permiso("prd-consultar"))]


def _heredada(
    conn: Connection, clase: Clase, alcance: int, tipo: dict[str, Any], fecha: date
) -> tuple[list[dict[str, object]] | None, bool]:
    if not alcance:
        return None, False
    if clase not in POR_SUBPRODUCTO:
        fila = (
            conn.execute(
                text("SELECT * FROM Credito.fn_ConfiguracionVigente(:clase,0,:fecha)"),
                {"clase": clase, "fecha": fecha},
            )
            .mappings()
            .first()
        )
        if fila:
            version = c.publicar(dict(fila) | {"CreadoPor": None})
            return version["filas"], version["porConfirmar"]
        return None, False
    id_tipo = int(tipo["IdTipoCredito"])
    if clase == "tasas":
        tasas = repository.tasas_heredadas(conn, id_tipo, fecha, None, alcance)
        return [
            {
                "montoMinimo": str(t["monto_minimo"] or 0),
                "montoMaximo": str(t["monto_maximo"])
                if t["monto_maximo"] is not None
                else None,
                "plazoMinimoMeses": 1,
                "plazoMaximoMeses": t["plazo_maximo_meses"],
                "tasaNominalAnual": str(t["tasa_nominal_anual"]),
            }
            for t in tasas
        ], False
    if clase in {"seguros", "impuestos"}:
        rubros = (
            repository.seguros_activos(conn, id_tipo, fecha)
            if clase == "seguros"
            else repository.impuestos_activos(conn, id_tipo, fecha)
        )
        return [
            {
                "codigo": r["codigo"],
                "nombre": r["nombre"],
                "tipoCalculo": "Porcentaje"
                if r["tipo_calculo"] == "Porcentaje"
                else "Fijo",
                "valor": str(r["valor"]),
                "idCuentaContable": r["id_cuenta_contable"],
                "obligatorio": r["obligatorio"],
            }
            for r in rubros
        ], False
    return None, False


@router.get(
    "/configuracion/{clase}",
    response_model=Configuracion,
    dependencies=LECTURA,
)
def consultar(
    clase: Clase, conn: Db, alcance: Alcance = 0, fecha: date | None = None
) -> dict[str, Any]:
    tipo = c.alcance(conn, clase, alcance)
    dia = fecha or c.fecha_contable(conn)
    heredada, por_confirmar = _heredada(conn, clase, alcance, tipo, dia)
    return {
        "fechaConsulta": dia,
        "versiones": [c.publicar(v) for v in c.versiones(conn, clase, alcance)],
        "baseHeredada": heredada,
        "basePorConfirmar": por_confirmar,
    }


@router.put(
    "/configuracion/{clase}",
    response_model=SolicitudAceptada,
    status_code=202,
    dependencies=[Depends(require_permiso(c.PERMISO))],
)
def proponer(
    clase: Clase,
    datos: CambioConfiguracion,
    usuario: UsuarioActual,
    request: Request,
    conn: Db,
    actor: apr.Actual,
    cola: apr.Cola,
    alcance: Alcance = 0,
) -> SolicitudAceptada:
    dia = c.fecha_contable(conn)
    conn.rollback()
    solicitud = cola.solicitar(
        actor,
        c.CODIGO,
        Objetivo(c.TIPO_OBJETIVO, f"{clase}:{alcance}", None),
        datos.model_dump(mode="json", by_alias=True),
        dia,
        apr.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=solicitud)


class NivelExigido(CamelModel):
    nivel_requerido: int
    aprobaciones_requeridas: int
    ponderacion_requerida: int
    # Cualquiera de estos; vacío: basta el nivel
    organos_requeridos: list[Organo]
    motivos: list[niveles.Motivo]


@router.get(
    "/niveles-aprobacion",
    operation_id="CRESimularNivel",
    dependencies=LECTURA,
)
def simular_nivel(
    conn: Db,
    usuario: UsuarioActual,
    monto: Annotated[Decimal, Query(gt=0, max_digits=18, decimal_places=2)],
    id_tipo_credito: Annotated[
        int, Query(alias="idTipoCredito", ge=0, le=2147483647)
    ] = 0,
    criterio: Annotated[list[Criterio] | None, Query(max_length=7)] = None,
    id_agencia: Annotated[
        str | None, Query(alias="idAgencia", pattern=r"^\d{3}$")
    ] = None,
    operacion: niveles.Operacion = "OTORGAMIENTO",
    original_consejo: Annotated[bool, Query(alias="originalConsejo")] = False,
    fecha: date | None = None,
) -> NivelExigido:
    """Quién tendría que aprobar una operación con la configuración vigente. No lee
    ninguna solicitud: los criterios los elige quien consulta."""
    c.alcance(conn, "niveles", id_tipo_credito)
    exigencia = niveles.resolver(
        conn,
        monto=monto,
        fecha=fecha or c.fecha_contable(conn),
        agencia=id_agencia or usuario.agencia() or "",
        tipo=id_tipo_credito,
        criterios={"OFICINA", *(criterio or [])},
        operacion=operacion,
        original=niveles.Original(consejo=original_consejo),
    )
    return NivelExigido(
        nivel_requerido=exigencia.nivel,
        aprobaciones_requeridas=exigencia.votos,
        ponderacion_requerida=exigencia.ponderacion,
        organos_requeridos=list(exigencia.organos),
        motivos=list(exigencia.motivos),
    )


def _politica(conn: Connection, clave: str) -> dict[str, Any]:
    parametro = general.definicion(conn, f"CRE_{clave}")
    if parametro["Modulo"] != c.MODULO_POLITICA:
        raise problema(
            404, "PARAMETRO_NO_ENCONTRADO", "La política de crédito no existe."
        )
    return parametro


@router.get(
    "/parametros-politica",
    operation_id="CRE26",
    response_model=Politica,
    dependencies=[Depends(require_roles("ADMIN", "SUPERVISOR", "APROBADOR_CREDITO"))],
)
def politica(conn: Db, fecha: date | None = None) -> dict[str, Any]:
    hoy = c.fecha_contable(conn)
    dia = fecha or hoy
    filas = conn.execute(
        text("""
            SELECT SUBSTRING(p.Clave,5,60) AS clave, p.Descripcion AS descripcion,
                   p.TipoDato AS tipoDato, p.Unidad AS unidad, v.IdParametroValor AS idParametro,
                   v.VigenciaDesde AS vigenciaDesde, v.VigenciaHasta AS vigenciaHasta,
                   v.Valor AS valor, v.IdSolicitud AS idSolicitud,
                   CAST(CASE WHEN p.Clave LIKE 'CRE[_]TASA[_]MAXIMA[_]%'
                                  AND v.IdSolicitud IS NULL THEN 1 ELSE 0 END AS bit) AS porConfirmar
            FROM Parametros.Parametro p
            LEFT JOIN Parametros.ParametroValor v
              ON p.IdParametro=v.IdParametro AND v.IdAgencia IS NULL AND v.Estado='A'
             AND v.VigenciaDesde<=:fecha AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta>=:fecha)
            WHERE p.Modulo=:modulo AND p.Estado='A'
            ORDER BY p.Clave
        """),
        {"fecha": dia, "modulo": c.MODULO_POLITICA},
    ).mappings()
    return {
        "fechaConsulta": dia,
        "fechaContable": hoy,
        "parametros": [dict(fila) for fila in filas],
    }


@router.put(
    "/parametros-politica/{clave}",
    operation_id="CRE27",
    response_model=SolicitudAceptada,
    status_code=202,
    dependencies=[Depends(require_roles("ADMIN"))],
)
def proponer_politica(
    clave: Clave,
    datos: CambioPolitica,
    usuario: UsuarioActual,
    request: Request,
    conn: Db,
    actor: apr.Actual,
    cola: apr.Cola,
) -> SolicitudAceptada:
    dia = c.fecha_contable(conn)
    parametro = _politica(conn, clave)
    conn.rollback()
    solicitud = cola.solicitar(
        actor,
        "PAR-EDITAR",
        Objetivo("Parametro", parametro["Clave"], None),
        datos.model_dump(mode="json", by_alias=True),
        dia,
        apr.contexto(request, usuario),
    )
    return SolicitudAceptada(id_solicitud=solicitud)
