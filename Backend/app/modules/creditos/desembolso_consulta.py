"""Consultas del supervisor para la bandeja de desembolsos."""

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import Connection, text
from sqlalchemy.engine import RowMapping

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.schemas import CamelModel
from app.core.security.auth import (
    Usuario,
    UsuarioActual,
    require_permiso,
    require_roles,
)
from app.core.security.operador import exigir_agencia, exigir_agencia_autorizada
from app.modules.aprobaciones import identidad
from app.modules.creditos import desembolso, desembolso_sis
from app.modules.creditos.firmas import Requisito
from app.modules.creditos.solicitudes_api import Db, IdSolicitud, Limite, Pagina
from app.modules.transacciones import nucleo

router = APIRouter(
    prefix="/creditos/solicitudes",
    route_class=ProblemDetailsRoute,
    responses=RESPUESTAS_ERROR,
    dependencies=[
        Depends(require_roles("SUPERVISOR", "ADMIN")),
        Depends(require_permiso("cre-desembolsar")),
    ],
)


class DesembolsoPendiente(CamelModel):
    id_solicitud: int
    numero_solicitud: str
    id_cliente: int
    nombre_cliente: str
    producto: str
    monto_aprobado: str
    tasa_nominal_anual: str
    plazo_meses: int
    id_cuenta_destino: int | None


class ComprobanteDesembolso(CamelModel):
    id_credito: int
    id_transaccion: int
    comprobante: str
    principal: str
    solca: str
    neto: str


class VistaDesembolso(DesembolsoPendiente):
    estado_solicitud: str
    requisitos: list[Requisito]
    solca: str | None
    neto: str | None
    bloqueos: list[str]
    puede_desembolsar: bool
    comprobante: ComprobanteDesembolso | None


_SOLICITUDES = """
    SELECT s.IdSolicitud,s.NumeroSolicitud,s.IdCliente,s.Monto,s.TasaNominalAnual,
           s.PlazoMeses,s.IdCuentaDestino,s.Estado,s.CreadoPor,s.AprobadoPor,
           LTRIM(RTRIM(COALESCE(NULLIF(cl.RazonSocial,N''),
                                CONCAT(cl.Nombres,N' ',cl.Apellidos)))) AS NombreCliente,
           COALESCE(sub.NombreSubProducto,tipo.Nombre) AS Producto,
           cl.Estado AS EstadoCliente,
           COALESCE(s.InicioVigenciaAprobacion,CAST(s.FechaResolucion AS date)) AS InicioVigencia,
           (SELECT MAX(d.VersionPlan) FROM Credito.CreditoPlanDocumento d
            WHERE d.IdSolicitud=s.IdSolicitud) AS VersionPlan
    FROM Credito.CreditoSolicitud s
    JOIN Clientes.Cliente cl ON cl.IdCliente=s.IdCliente
    JOIN Credito.TipoCredito tipo ON tipo.IdTipoCredito=s.IdTipoCredito
    LEFT JOIN ProductosFinancieros.SubProducto sub ON sub.IdSubProducto=s.IdSubProducto
    WHERE s.IdAgencia=:agencia
"""


def operador_desembolso(usuario: Usuario) -> tuple[str, int]:
    agencia = exigir_agencia_autorizada(usuario, exigir_agencia(usuario))
    if usuario.id_organizacion is None:
        raise problema(
            403, "ORGANIZACION_NO_AUTORIZADA", "Se requiere una organización activa."
        )
    operador = identidad.vigente(usuario.id_usuario, usuario.id_organizacion)
    operador.alcance(agencia)
    if not {"SUPERVISOR", "ADMIN"} & set(operador.roles) or (
        "cre-desembolsar" not in operador.permisos
    ):
        raise problema(403, "SIN_PERMISO", "La identidad ya no puede desembolsar.")
    return agencia, operador.id_interno


def _resumen(fila: RowMapping) -> DesembolsoPendiente:
    return DesembolsoPendiente(
        id_solicitud=fila["IdSolicitud"],
        numero_solicitud=fila["NumeroSolicitud"],
        id_cliente=fila["IdCliente"],
        nombre_cliente=fila["NombreCliente"],
        producto=fila["Producto"],
        monto_aprobado=format(fila["Monto"], ".2f"),
        tasa_nominal_anual=format(fila["TasaNominalAnual"], "f"),
        plazo_meses=fila["PlazoMeses"],
        id_cuenta_destino=fila["IdCuentaDestino"],
    )


def listar(
    conn: Connection, agencia: str, pagina: int, limite: int
) -> list[DesembolsoPendiente]:
    filas = conn.execute(
        text(
            _SOLICITUDES
            + """
              AND s.Estado='APROBADA'
            ORDER BY s.IdSolicitud DESC
            OFFSET :desplazamiento ROWS FETCH NEXT :limite ROWS ONLY
            """
        ),
        {"agencia": agencia, "desplazamiento": (pagina - 1) * limite, "limite": limite},
    ).mappings()
    return [_resumen(fila) for fila in filas]


def detalle(
    conn: Connection,
    id_solicitud: int,
    agencia: str,
    actor: int,
) -> VistaDesembolso:
    fila = (
        conn.execute(
            text(
                _SOLICITUDES
                + " AND s.IdSolicitud=:id AND s.Estado IN ('APROBADA','DESEMBOLSADA')"
            ),
            {"agencia": agencia, "id": id_solicitud},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
    solca = neto = None
    comprobante = None
    requisitos: list[Requisito] = []
    bloqueos: list[str] = []
    if fila["Estado"] == "DESEMBOLSADA":
        bloqueos.append("SOLICITUD_YA_DESEMBOLSADA")
        comprobante = _recuperar_comprobante(conn, id_solicitud, agencia, actor)
        if comprobante is not None:
            solca, neto = comprobante.solca, comprobante.neto
    else:
        id_fecha = nucleo.fecha_contable(conn, nucleo.reloj(conn))
        calendario = desembolso.contabilidad_repo.obtener_por_id(conn, id_fecha)
        if calendario is None:
            raise problema(
                409, "FECHA_CONTABLE_NO_DISPONIBLE", "Falta la fecha contable."
            )
        requisitos = desembolso.requisitos_desembolso(
            conn, id_solicitud, fila, calendario["fecha"]
        )
        bloqueos.extend(r.codigo for r in requisitos if r.estado != "CUMPLIDO")
        if fila["EstadoCliente"] != "Activo":
            bloqueos.append("CLIENTE_HABILITADO")
        if desembolso.participa_en_solicitud(conn, id_solicitud, fila, actor):
            bloqueos.append("SEGREGACION_DESEMBOLSO")
        try:
            orden = desembolso_sis.preparar_orden(conn, id_solicitud, agencia)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            bloqueos.append(
                exc.detail.get("code", "ORDEN_NO_DISPONIBLE")
                if isinstance(exc.detail, dict)
                else "ORDEN_NO_DISPONIBLE"
            )
        else:
            if orden.neto <= 0:
                bloqueos.append("PLAN_DESACTUALIZADO")
            else:
                solca, neto = format(orden.impuesto, ".2f"), format(orden.neto, ".2f")

    return VistaDesembolso(
        **_resumen(fila).model_dump(),
        estado_solicitud=fila["Estado"],
        requisitos=requisitos,
        solca=solca,
        neto=neto,
        bloqueos=list(dict.fromkeys(bloqueos)),
        puede_desembolsar=not bloqueos,
        comprobante=comprobante,
    )


def _recuperar_comprobante(
    conn: Connection, id_solicitud: int, agencia: str, actor: int
) -> ComprobanteDesembolso | None:
    try:
        datos = desembolso_sis.comprobante(conn, id_solicitud, agencia, actor)
    except HTTPException as exc:
        historico_incompleto = (
            exc.status_code == 409
            and isinstance(exc.detail, dict)
            and exc.detail.get("code") == "COMPROBANTE_HISTORICO_INCOMPLETO"
        )
        if exc.status_code == 403 or historico_incompleto:
            return None
        raise
    return ComprobanteDesembolso.model_validate(datos) if datos else None


@router.get(
    "/desembolsos/pendientes",
    operation_id="CREDesembolsosPendientes",
    openapi_extra={"x-roles": ["SUPERVISOR"]},
)
def listar_pendientes(
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
    pagina: Pagina = 1,
    limite: Limite = 25,
) -> list[DesembolsoPendiente]:
    agencia, _ = operador_desembolso(usuario)
    response.headers["Cache-Control"] = "no-store"
    return listar(conn, agencia, pagina, limite)


@router.get(
    "/{idSolicitud}/desembolso",
    operation_id="CREVistaDesembolso",
    openapi_extra={"x-roles": ["SUPERVISOR"]},
)
def vista_desembolso(
    idSolicitud: IdSolicitud,
    conn: Db,
    usuario: UsuarioActual,
    response: Response,
) -> VistaDesembolso:
    agencia, actor = operador_desembolso(usuario)
    response.headers["Cache-Control"] = "no-store"
    return detalle(conn, idSolicitud, agencia, actor)
