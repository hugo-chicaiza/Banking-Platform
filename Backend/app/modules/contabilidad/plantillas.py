"""Administración y simulación de versiones del motor E4-01."""

import hashlib
import json
from collections import Counter
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from app.core.api.errors import RESPUESTAS_ERROR, ProblemDetailsRoute, problema
from app.core.api.middleware import ip_cliente
from app.core.api.schemas import ValidarDecimal
from app.core.database.db import cooperativa
from app.core.security.auth import (
    Usuario,
    UsuarioActual,
    require_permiso,
    require_roles,
)
from app.core.security.operador import (
    IdInterno,
    RegistroAuditado,
    agencia_de_consulta,
    auditar,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.aprobaciones.contratos import SolicitudResumen
from app.modules.aprobaciones.identidad import Actor
from app.modules.aprobaciones.registro import Objetivo, Operacion, Plan
from app.modules.contabilidad import repository
from app.modules.contabilidad.asientos import (
    ErrorContable,
    cuenta_imputable_ordinaria,
    resolver_lineas,
)
from app.modules.contabilidad.boveda_versionada import ambito_boveda
from app.modules.contabilidad.reglas import CatalogoReglas, listar_reglas
from app.modules.contabilidad.schemas import INT32_MAX

_LECTURA = require_roles("CONTADOR", "AUDITOR", "ADMIN", "SUPERVISOR")
_EDICION = require_permiso("con-plantilla-editar")


def _acceso(usuario: UsuarioActual, request: Request) -> Usuario:
    """Consultar (GET): CONTADOR, ADMIN, SUPERVISOR y AUDITOR. Crear, simular y solicitar
    (POST): con-plantilla-editar (CONTADOR, ADMIN y SUPERVISOR); el AUDITOR solo consulta.
    Con el editor de funciones activo, cada guarda autoriza la función de su método y ruta."""
    if request.method == "GET":
        return _LECTURA(usuario, request)
    return _EDICION(usuario, request)


router = APIRouter(
    route_class=ProblemDetailsRoute,
    dependencies=[Depends(_acceso)],
)
Db = Annotated[Connection, Depends(cooperativa)]
IdContable = Annotated[int, Path(ge=1, le=INT32_MAX)]
IdCuenta = Annotated[int, Field(gt=0, le=INT32_MAX)]
_PAGO_JUDICIAL = "CUENTAS_RETENCION_PAGO"
_ORIGEN_NUEVA_FAMILIA = {
    "ORG_TRASPASO_OFICINA": "AJUSTE",
    "RET_EFECTIVO_CAJA": "CAJA",
    "RET_EFECTIVO_ATM": "ATM",
    "DEV_ATM": "ATM",
    "CAJA_FALTANTE": "CAJA",
    "CAJA_SOBRANTE": "CAJA",
    "ATM_FALTANTE": "ATM",
    "ATM_SOBRANTE": "ATM",
    "CUENTAS_TRANSFERENCIA_INTERNA": "CUENTAS",
    "CUENTAS_COMISION": "CUENTAS",
    "CREDITO_DESEMBOLSO_CUENTA": "CREDITO",
    "CREDITO_PAGO_CUENTA": "CREDITO",
    "CUENTAS_INTERES_DEVENGO": "CUENTAS",
    "CUENTAS_INTERES_CAPITALIZACION": "CUENTAS",
    "CREDITO_INTERES_DEVENGO": "CREDITO",
    "CREDITO_SEGURO_COBRO_CUENTA": "CREDITO",
    "APORTE_CERTIFICADO": "CAJA",
    "APORTE_REDENCION_CAJA": "CAJA",
    "APORTE_REDENCION_AHORRO": "CUENTAS",
    "APORTE_DESDE_AHORRO": "CUENTAS",
    _PAGO_JUDICIAL: "CUENTAS",
    "RED_COMISION_CAUSADA": "TARJETA",
    "RED_INTERCHANGE_GANADO": "TARJETA",
    "CON_PRIMA_SEGURO_DEPOSITOS": "CIERRE",
    "CON_DEPOSITOS_NO_CUBIERTOS_ALTA": "CIERRE",
    "CON_DEPOSITOS_NO_CUBIERTOS_BAJA": "CIERRE",
}


class Linea(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lado: Literal["DEBITO", "CREDITO"]
    origen: Literal["FIJA", "PRODUCTO", "CONTRAPRODUCTO", "COMISION"]
    base: Literal[
        "PRINCIPAL",
        "COMISION",
        "IMPUESTO",
        "INTERES",
        "MORA",
        "SEGURO",
        "DIFERENCIA",
        "TOTAL",
        "PRIMA_FIJA",
        "PRIMA_VARIABLE",
    ]
    cuenta: IdCuenta | None = None
    rol: str | None = Field(default=None, min_length=1, max_length=30)


class Version(BaseModel):
    model_config = ConfigDict(extra="forbid")

    codigoPlantilla: str | None = Field(default=None, min_length=1, max_length=50)
    idConceptoContable: int | None = Field(
        default=None,
        strict=True,
        gt=0,
        le=INT32_MAX,
        description="Concepto para alta inicial o corrección de APORTE_REDENCION_CAJA.",
    )
    soloPrimeraVersion: bool = False
    vigenciaDesde: date
    nombre: str = Field(min_length=1, max_length=100)
    lineas: list[Linea] = Field(min_length=2, max_length=100)


class VersionSolicitada(BaseModel):
    idPlantillaAsiento: int
    idSolicitud: int


class Simulacion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lineas: list[Linea] = Field(min_length=2, max_length=100)
    montos: dict[
        str, Annotated[Decimal, Field(max_digits=18, decimal_places=2), ValidarDecimal]
    ]
    producto: dict[str, IdCuenta] = Field(default_factory=dict)
    contraproducto: dict[str, IdCuenta] = Field(default_factory=dict)
    comision: IdCuenta | None = None


def validar_lineas(conn: Connection, lineas: list[Linea]) -> list[dict[str, Any]]:
    balance: Counter[str] = Counter()
    resultado = []
    for linea in lineas:
        balance[linea.base] += 1 if linea.lado == "DEBITO" else -1
    if any(balance.values()):
        raise problema(
            422,
            "PLANTILLA_NO_CUADRA",
            "Cada base debe tener el mismo número de débitos y créditos.",
        )
    for orden, linea in enumerate(lineas, 1):
        cuenta = {}
        if linea.origen == "FIJA" and linea.cuenta is not None and linea.rol is None:
            cuenta = repository.cuenta_para_plantilla(conn, linea.cuenta) or {}
            if not cuenta_imputable_ordinaria(cuenta):
                raise problema(
                    422,
                    "CUENTA_CONTABLE_NO_HABILITADA",
                    "La cuenta fija debe ser activa, imputable y del último nivel.",
                )
        elif (
            linea.origen in ("PRODUCTO", "CONTRAPRODUCTO")
            and linea.cuenta is None
            and linea.rol
        ):
            existe = conn.execute(
                text("""
                SELECT 1 FROM Contabilidad.RolCuentaProducto WITH (HOLDLOCK) WHERE CodigoRol=:rol
            """),
                {"rol": linea.rol},
            ).first()
            if existe is None:
                raise problema(422, "ROL_NO_DEFINIDO", "El rol contable no existe.")
        elif (linea.origen, linea.cuenta, linea.rol) != ("COMISION", None, None):
            raise problema(
                422, "ORIGEN_INVALIDO", "Revise la cuenta o el rol de la línea."
            )
        resultado.append(
            {
                **cuenta,
                "Orden": orden,
                "IdCuentaContable": linea.cuenta,
                "CodigoRol": linea.rol,
                "OrigenCuenta": linea.origen,
                "TipoMovimiento": linea.lado,
                "ComponenteImporte": linea.base,
            }
        )
    return resultado


def _validar_lineas_boveda(
    ambito: tuple[str, str, str], lineas: list[dict[str, Any]]
) -> None:
    _, tipo, naturaleza = ambito
    cuentas = {l["TipoMovimiento"]: l.get("CodigoCuenta") for l in lineas}
    base = "DIFERENCIA" if tipo.startswith("AJUSTE") else "PRINCIPAL"
    efectivo = "DEBITO" if naturaleza == "I" else "CREDITO"
    contraparte = "CREDITO" if naturaleza == "I" else "DEBITO"
    permitidas = {
        "TRASLADO": {"19080505"},
        "AJUSTEFALTANTE": {"19902505"},
        "AJUSTESOBRANTE": {"299005"},
        "PROVISIONEXTERNA": {"110305", "110310", "110315", "110320"},
        "ENVIOEXCEDENTE": {"110305", "110310", "110315", "110320"},
    }
    efectivo_boveda = "11010505"
    debe, haber = cuentas.get("DEBITO") or "", cuentas.get("CREDITO") or ""
    if tipo == "FALTANTETRANSITO":
        cuentas_validas = (debe, haber) == ("19902505", "19080505")
    elif tipo == "SOBRANTETRANSITO":
        cuentas_validas = (debe, haber) == ("19080505", "299005")
    elif tipo in permitidas:
        cuentas_validas = (
            cuentas.get(efectivo) == efectivo_boveda
            and cuentas.get(contraparte) in permitidas[tipo]
        )
    else:
        por_cobrar_valida = haber.startswith("1") and haber != efectivo_boveda
        cuentas_validas = por_cobrar_valida and (
            (tipo == "REPOSICIONFALTANTE" and debe == efectivo_boveda)
            or (tipo == "DESCUENTOFALTANTE" and debe.startswith("2"))
            or (
                tipo == "JUSTIFICAFALTANTE" and debe not in {"", haber, efectivo_boveda}
            )
        )
    if (
        len(lineas) != 2
        or any(
            l["OrigenCuenta"] != "FIJA" or l["ComponenteImporte"] != base
            for l in lineas
        )
        or not cuentas_validas
    ):
        raise problema(
            422,
            "MATRIZ_BOVEDA_INVALIDA",
            "Revise efectivo, contrapartida y base de la operación.",
        )


def _validar_lineas_pago_judicial(lineas: list[dict[str, Any]]) -> None:
    esperadas = {
        ("DEBITO", "PRODUCTO", "RESTRINGIDO", "PRINCIPAL", None),
        ("CREDITO", "CONTRAPRODUCTO", "CAPITAL", "PRINCIPAL", None),
    }
    recibidas = {
        (
            linea["TipoMovimiento"],
            linea["OrigenCuenta"],
            linea["CodigoRol"],
            linea["ComponenteImporte"],
            linea["IdCuentaContable"],
        )
        for linea in lineas
    }
    if len(lineas) != 2 or recibidas != esperadas:
        raise problema(
            422,
            "MATRIZ_PAGO_JUDICIAL_INVALIDA",
            "Use débito PRODUCTO/RESTRINGIDO y crédito CONTRAPRODUCTO/CAPITAL, ambos sobre PRINCIPAL y sin cuenta fija.",
        )


def _validar_lineas_traspaso(lineas: list[dict[str, Any]]) -> None:
    """Traspaso entre oficinas: dos líneas variables contra una misma cuenta puente."""
    recibidas = sorted(
        (
            linea["TipoMovimiento"],
            linea["OrigenCuenta"],
            linea["CodigoRol"] or "",
            linea["ComponenteImporte"],
        )
        for linea in lineas
    )
    puentes = {l["IdCuentaContable"] for l in lineas if l["OrigenCuenta"] == "FIJA"}
    if recibidas != _LINEAS_TRASPASO or len(puentes) != 1:
        raise problema(
            422,
            "MATRIZ_TRASPASO_INVALIDA",
            "Use débito PRODUCTO/CAPITAL y crédito FIJA puente sobre PRINCIPAL, y "
            "débito FIJA puente y crédito CONTRAPRODUCTO/CAPITAL sobre TOTAL.",
        )


_LINEAS_TRASPASO = [
    ("CREDITO", "CONTRAPRODUCTO", "CAPITAL", "TOTAL"),
    ("CREDITO", "FIJA", "", "PRINCIPAL"),
    ("DEBITO", "FIJA", "", "TOTAL"),
    ("DEBITO", "PRODUCTO", "CAPITAL", "PRINCIPAL"),
]


def _listar(
    conn: Connection,
    id_tipo: int | None = None,
    q: str | None = None,
    codigo: str | None = None,
    estado: int | None = None,
    origen: str | None = None,
) -> list[dict[str, Any]]:
    filas = conn.execute(
        text("""
        SELECT p.IdPlantillaAsiento, p.CodigoPlantilla, p.Version, p.Nombre,
               p.VigenciaDesde, p.VigenciaHasta, p.Estado, p.CreadoPor, p.AprobadoPor,
               p.FechaAprobacion, p.Origen, p.IdTipoAsiento, p.IdConceptoContable,
               t.Codigo AS CodigoTipoAsiento, t.Nombre AS NombreTipoAsiento,
               c.CodigoConcepto, c.ConceptoDetalle
        FROM Contabilidad.PlantillaAsiento p
        LEFT JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento=p.IdTipoAsiento
        LEFT JOIN Contabilidad.ConceptoContable c ON c.IdConceptoContable=p.IdConceptoContable
        WHERE (:id IS NULL OR p.IdTipoAsiento=:id)
          AND (:codigo IS NULL OR p.CodigoPlantilla=:codigo)
          AND (:q IS NULL OR CHARINDEX(:q,p.Nombre)>0 OR CHARINDEX(:q,p.CodigoPlantilla)>0)
          AND (:estado IS NULL OR p.Estado=:estado)
          AND (:origen IS NULL OR p.Origen=:origen)
        ORDER BY p.CodigoPlantilla, p.Version DESC, p.IdPlantillaAsiento DESC
    """),
        {"id": id_tipo, "q": q, "codigo": codigo, "estado": estado, "origen": origen},
    ).mappings()
    return [dict(f) for f in filas]


@router.get(
    "/plantillas", responses={400: RESPUESTAS_ERROR[400], 403: RESPUESTAS_ERROR[403]}
)
def listar_global(
    conn: Db,
    usuario: UsuarioActual,
    q: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    codigo: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    estado: Annotated[int | None, Query(ge=0, le=1)] = None,
    origen: Annotated[str | None, Query(min_length=1, max_length=30)] = None,
    id_tipo: Annotated[
        int | None, Query(alias="idTipoAsiento", ge=1, le=INT32_MAX)
    ] = None,
) -> list[dict[str, Any]]:
    return _filtrar_ambito(_listar(conn, id_tipo, q, codigo, estado, origen), usuario)


@router.get(
    "/reglas-contables",
    response_model=CatalogoReglas,
    responses={
        400: RESPUESTAS_ERROR[400],
        401: RESPUESTAS_ERROR[401],
        403: RESPUESTAS_ERROR[403],
        "4XX": {**RESPUESTAS_ERROR[400], "description": "Error de cliente"},
    },
)
def catalogo_reglas(
    conn: Db,
    usuario: UsuarioActual,
    fecha: Annotated[date | None, Query()] = None,
    agencia: Annotated[str | None, Query(pattern=r"^[0-9]{3}$")] = None,
) -> dict[str, Any]:
    return listar_reglas(conn, agencia_de_consulta(usuario, agencia), fecha)


@router.get("/tipos-asiento/{id_tipo}/plantillas")
def listar(
    conn: Db, id_tipo: IdContable, usuario: UsuarioActual
) -> list[dict[str, Any]]:
    return _filtrar_ambito(_listar(conn, id_tipo), usuario)


def _filtrar_ambito(
    filas: list[dict[str, Any]], usuario: UsuarioActual
) -> list[dict[str, Any]]:
    global_admin = "ADMIN" in usuario.roles and not (
        {"CAJERO", "ASESOR"} & set(usuario.roles)
    )
    return [
        fila
        for fila in filas
        if global_admin
        or (ambito := ambito_boveda(fila.get("CodigoPlantilla", ""))) is None
        or ambito[0] in usuario.agencias_permitidas()
    ]


@router.get("/plantillas/catalogos")
def catalogos(conn: Db) -> dict[str, list[dict[str, Any]]]:
    tipos = (
        conn.execute(
            text("""
        SELECT IdTipoAsiento, Codigo, Nombre, Descripcion, EsManual, Estado
        FROM Contabilidad.TiposAsiento ORDER BY Nombre, IdTipoAsiento
    """)
        )
        .mappings()
        .all()
    )
    conceptos = (
        conn.execute(
            text("""
        SELECT IdConceptoContable, CodigoConcepto, ConceptoDetalle, Estado
        FROM Contabilidad.ConceptoContable ORDER BY CodigoConcepto, IdConceptoContable
    """)
        )
        .mappings()
        .all()
    )
    return {
        "tiposAsiento": [dict(fila) for fila in tipos],
        "conceptosContables": [dict(fila) for fila in conceptos],
    }


@router.get("/plantillas/{id_plantilla}")
def detalle(
    conn: Db, id_plantilla: IdContable, usuario: UsuarioActual
) -> dict[str, Any]:
    fila = (
        conn.execute(
            text("""
        SELECT p.*, t.Codigo AS CodigoTipoAsiento, t.Nombre AS NombreTipoAsiento,
               c.CodigoConcepto, c.ConceptoDetalle
        FROM Contabilidad.PlantillaAsiento p
        LEFT JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento=p.IdTipoAsiento
        LEFT JOIN Contabilidad.ConceptoContable c ON c.IdConceptoContable=p.IdConceptoContable
        WHERE p.IdPlantillaAsiento=:id
    """),
            {"id": id_plantilla},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "PLANTILLA_NO_DEFINIDA", "La plantilla no existe.")
    ambito = ambito_boveda(fila.get("CodigoPlantilla", ""))
    if ambito:
        exigir_agencia_autorizada(usuario, ambito[0])
    fila = dict(fila)
    fila.pop("IdEntidad", None)
    return {
        **fila,
        "lineas": repository.obtener_lineas_plantilla(
            conn, id_plantilla, para_detalle=True
        ),
    }


@router.get(
    "/plantillas/{id_plantilla}/solicitudes", response_model=SolicitudResumen | None
)
def solicitud_version(
    conn: Db, id_plantilla: IdContable, usuario: UsuarioActual
) -> SolicitudResumen | None:
    from app.modules.aprobaciones import lecturas
    from app.modules.aprobaciones import router as aprobaciones

    codigo = conn.scalar(
        text("""
        SELECT CodigoPlantilla FROM Contabilidad.PlantillaAsiento WHERE IdPlantillaAsiento=:id
    """),
        {"id": id_plantilla},
    )
    ambito = ambito_boveda(codigo or "")
    return lecturas.solicitud_global_por_objetivo(
        aprobaciones.servicio(),
        aprobaciones.actual(usuario),
        OPERACION_PLANTILLA,
        str(id_plantilla),
        ambito[0] if ambito else None,
    )


def crear(
    conn: Db,
    id_tipo: int,
    datos: Version,
    id_interno: IdInterno,
    registro: RegistroAuditado | None = None,
) -> dict[str, int]:
    actor = exigir_id_interno(id_interno)
    if datos.soloPrimeraVersion and (
        datos.codigoPlantilla is None or datos.idConceptoContable is None
    ):
        raise problema(
            422, "FAMILIA_REQUERIDA", "Indique código y concepto para el alta inicial."
        )
    with conn.begin():
        lineas = validar_lineas(conn, datos.lineas)
        ambito = ambito_boveda(datos.codigoPlantilla or "")
        if ambito:
            _validar_lineas_boveda(ambito, lineas)
            if (
                conn.scalar(
                    text("""
                SELECT 1 FROM Organizacion.Agencia WHERE IdAgencia=:id AND Estado='A'
            """),
                    {"id": ambito[0]},
                )
                is None
            ):
                raise problema(
                    422, "AGENCIA_NO_ACTIVA", "La familia requiere una agencia activa."
                )
        tipo = (
            conn.execute(
                text("""
            SELECT TOP (1) CodigoPlantilla, Version, Origen, IdConceptoContable
            FROM Contabilidad.PlantillaAsiento WITH (UPDLOCK,HOLDLOCK)
            WHERE IdTipoAsiento=:tipo AND (:codigo IS NULL OR CodigoPlantilla=:codigo)
            ORDER BY Version DESC, IdPlantillaAsiento DESC
        """),
                {"tipo": id_tipo, "codigo": datos.codigoPlantilla},
            )
            .mappings()
            .one_or_none()
        )
        if datos.soloPrimeraVersion and tipo is not None:
            raise problema(409, "FAMILIA_EXISTENTE", "La familia ya tiene una versión.")
        if tipo is None and datos.idConceptoContable is not None:
            origen = (
                "BOVEDA"
                if ambito
                else _ORIGEN_NUEVA_FAMILIA.get(datos.codigoPlantilla or "")
            )
            if origen is None:
                raise problema(
                    422,
                    "FAMILIA_NO_HABILITADA",
                    "La familia inicial no está habilitada.",
                )
            tipo = (
                conn.execute(
                    text("""
                SELECT :codigo AS CodigoPlantilla, 0 AS Version, :origen AS Origen,
                       c.IdConceptoContable
                FROM Contabilidad.TiposAsiento t
                CROSS JOIN Contabilidad.ConceptoContable c
                WHERE t.IdTipoAsiento=:tipo AND t.Estado='A' AND t.EsManual=0
                  AND c.IdConceptoContable=:concepto AND c.Estado='Activo'
                  AND (:codigo<>:judicial OR
                       (t.Codigo=:judicial AND c.CodigoConcepto=:judicial))
                  AND NOT EXISTS (
                      SELECT 1 FROM Contabilidad.PlantillaAsiento p WITH (UPDLOCK,HOLDLOCK)
                      WHERE p.CodigoPlantilla=:codigo)
                """),
                    {
                        "codigo": datos.codigoPlantilla,
                        "judicial": _PAGO_JUDICIAL,
                        "origen": origen,
                        "tipo": id_tipo,
                        "concepto": datos.idConceptoContable,
                    },
                )
                .mappings()
                .one_or_none()
            )
            if tipo is None:
                raise problema(
                    409,
                    "FAMILIA_NO_DISPONIBLE",
                    "Revise el tipo, concepto o familia existente.",
                )
        elif (
            tipo is not None
            and datos.idConceptoContable is not None
            and (tipo["IdConceptoContable"] != datos.idConceptoContable)
        ):
            if (
                datos.codigoPlantilla != "APORTE_REDENCION_CAJA"
                or conn.scalar(
                    text("""
                    SELECT IdConceptoContable FROM Contabilidad.ConceptoContable
                    WHERE IdConceptoContable=:id AND CodigoConcepto='APORTE_REDENCION_CAJA'
                      AND Estado='Activo'
                """),
                    {"id": datos.idConceptoContable},
                )
                is None
            ):
                raise problema(
                    409,
                    "CONCEPTO_INCOMPATIBLE",
                    "La familia conserva su concepto o requiere el concepto activo de pago en caja.",
                )
            tipo = {**tipo, "IdConceptoContable": datos.idConceptoContable}
        if tipo is None:
            raise problema(
                404, "PLANTILLA_NO_DEFINIDA", "Falta la plantilla base del tipo."
            )
        if tipo["CodigoPlantilla"] == _PAGO_JUDICIAL:
            _validar_lineas_pago_judicial(lineas)
        if tipo["CodigoPlantilla"] == "ORG_TRASPASO_OFICINA":
            _validar_lineas_traspaso(lineas)
        familias = conn.execute(
            text("""
            SELECT COUNT(DISTINCT CodigoPlantilla) FROM Contabilidad.PlantillaAsiento
            WHERE IdTipoAsiento=:tipo AND (:codigo IS NULL OR CodigoPlantilla=:codigo)
        """),
            {"tipo": id_tipo, "codigo": datos.codigoPlantilla},
        ).scalar_one()
        if ambito_boveda(tipo["CodigoPlantilla"]) and not ambito:
            raise problema(
                422, "FAMILIA_REQUERIDA", "Indique el código de la familia de bóveda."
            )
        if tipo["Version"] != 0 and familias != 1:
            raise problema(
                409,
                "TIPO_AMBIGUO",
                "Indique codigoPlantilla para seleccionar una familia.",
            )
        id_plantilla = conn.execute(
            text("""
            INSERT Contabilidad.PlantillaAsiento
                (CodigoPlantilla, Version, Origen, IdTipoAsiento, IdConceptoContable,
                 Nombre, VigenciaDesde, Estado, CreadoPor)
            OUTPUT inserted.IdPlantillaAsiento
            VALUES (:CodigoPlantilla, :version, :Origen, :tipo, :IdConceptoContable,
                    :nombre, :desde, 0, :actor)
        """),
            {
                **tipo,
                "version": tipo["Version"] + 1,
                "tipo": id_tipo,
                "nombre": datos.nombre,
                "desde": datos.vigenciaDesde,
                "actor": actor,
            },
        ).scalar_one()
        conn.execute(
            text("""
            INSERT Contabilidad.PlantillaAsientoDetalle
                (IdPlantillaAsiento, Orden, IdCuentaContable, TipoMovimiento, ComponenteImporte,
                 OrigenCuenta, CodigoRol)
            VALUES (:id, :Orden, :IdCuentaContable, :TipoMovimiento, :ComponenteImporte,
                    :OrigenCuenta, :CodigoRol)
        """),
            [{**linea, "id": id_plantilla} for linea in lineas],
        )
        if registro is not None:
            registro.id_registro = str(id_plantilla)
            registro.confirmar(
                conn,
                cambios={
                    "idTipoAsiento": id_tipo,
                    "idConceptoContable": tipo["IdConceptoContable"],
                },
            )
        return {"idPlantillaAsiento": id_plantilla}


@router.post("/plantillas/simulaciones")
def simular(conn: Db, datos: Simulacion) -> dict[str, Any]:
    lineas = validar_lineas(conn, datos.lineas)
    cuentas: dict[tuple[str, str | None], int] = {
        (origen, rol): cuenta
        for origen, roles in (
            ("PRODUCTO", datos.producto),
            ("CONTRAPRODUCTO", datos.contraproducto),
        )
        for rol, cuenta in roles.items()
    }
    if datos.comision is not None:
        cuentas["COMISION", None] = datos.comision
    try:
        resultado = resolver_lineas(
            lineas, datos.montos, conn=conn, cuentas_por_rol=cuentas
        )
    except ErrorContable as error:
        raise problema(422, "SIMULACION_INVALIDA", str(error)) from error
    return {
        "lineas": resultado,
        "total": sum(f["monto"] for f in resultado if f["lado"] == "DEBITO"),
    }


def confirmar_aprobacion(
    conn: Connection, id_plantilla: int, aprobador: int, fecha_contable: date
) -> None:
    """Manejador interno. La cola valida permiso y proporciona el actor autenticado."""
    if not conn.in_transaction():
        raise RuntimeError("La aprobación requiere la transacción de la cola.")
    fila = (
        conn.execute(
            text("""
        SELECT CodigoPlantilla, CreadoPor, Estado, VigenciaDesde
        FROM Contabilidad.PlantillaAsiento WITH (UPDLOCK,HOLDLOCK)
        WHERE IdPlantillaAsiento=:id
    """),
            {"id": id_plantilla},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None or fila["CreadoPor"] is None or fila["Estado"]:
        raise problema(409, "PLANTILLA_NO_PENDIENTE", "La versión no está pendiente.")
    if fila["CreadoPor"] == aprobador:
        raise problema(403, "AUTOAPROBACION_PROHIBIDA", "Debe aprobar otra persona.")
    if fila["VigenciaDesde"] <= fecha_contable:
        raise problema(
            409,
            "VIGENCIA_INVALIDA",
            "La vigencia debe iniciar después del día contable actual.",
        )
    superpuesta = conn.execute(
        text("""
        SELECT 1 FROM Contabilidad.PlantillaAsiento WITH (UPDLOCK,HOLDLOCK)
        WHERE CodigoPlantilla=:codigo AND Estado=1 AND VigenciaDesde>=:desde
    """),
        {"codigo": fila["CodigoPlantilla"], "desde": fila["VigenciaDesde"]},
    ).first()
    if superpuesta is not None:
        raise problema(
            409,
            "VIGENCIA_SUPERPUESTA",
            "Ya existe una versión programada para esa fecha o después.",
        )
    lineas = repository.obtener_lineas_plantilla(
        conn, id_plantilla, para_imputacion=True
    )
    validadas = validar_lineas(
        conn,
        [
            Linea(
                lado=f["TipoMovimiento"],
                origen=f["OrigenCuenta"],
                base=f["ComponenteImporte"],
                cuenta=f["IdCuentaContable"],
                rol=f["CodigoRol"],
            )
            for f in lineas
        ],
    )
    ambito = ambito_boveda(fila["CodigoPlantilla"])
    if ambito:
        _validar_lineas_boveda(ambito, validadas)
    if fila["CodigoPlantilla"] == _PAGO_JUDICIAL:
        _validar_lineas_pago_judicial(validadas)
    if fila["CodigoPlantilla"] == "ORG_TRASPASO_OFICINA":
        _validar_lineas_traspaso(validadas)
    conn.execute(
        text("""
        UPDATE Contabilidad.PlantillaAsiento SET VigenciaHasta=DATEADD(day,-1,:desde)
        WHERE CodigoPlantilla=:codigo AND Estado=1 AND VigenciaDesde<:desde
          AND (VigenciaHasta IS NULL OR VigenciaHasta>=:desde);
        UPDATE Contabilidad.PlantillaAsiento SET Estado=1,AprobadoPor=:aprobador,
            FechaAprobacion=SYSUTCDATETIME() WHERE IdPlantillaAsiento=:id;
    """),
        {
            "id": id_plantilla,
            "aprobador": aprobador,
            "codigo": fila["CodigoPlantilla"],
            "desde": fila["VigenciaDesde"],
        },
    )


def _id_objetivo(objetivo: Objetivo) -> int:
    if objetivo.id.isascii() and objetivo.id.isdecimal():
        id_ = int(objetivo.id)
        if 0 < id_ <= 2147483647:
            return id_
    raise problema(422, "OBJETIVO_INVALIDO", "La version de plantilla no es valida.")


def _pendiente(conn: Connection, objetivo: Objetivo) -> dict[str, Any]:
    id_ = _id_objetivo(objetivo)
    repository.bloquear_contabilizacion(conn)
    fila = (
        conn.execute(
            text(
                "SELECT * FROM Contabilidad.PlantillaAsiento WITH (UPDLOCK,HOLDLOCK) WHERE IdPlantillaAsiento=:id"
            ),
            {"id": id_},
        )
        .mappings()
        .one_or_none()
    )
    if fila is None:
        raise problema(404, "PLANTILLA_NO_DEFINIDA", "La plantilla no existe.")
    ambito = ambito_boveda(fila["CodigoPlantilla"])
    if objetivo.agencia != (ambito[0] if ambito else None):
        raise problema(
            422, "OBJETIVO_INVALIDO", "La agencia debe coincidir con la familia."
        )
    if fila["Estado"] or fila["CreadoPor"] is None:
        raise problema(409, "PLANTILLA_NO_PENDIENTE", "La version no esta pendiente.")
    fila = dict(fila)
    fila.pop("IdEntidad", None)  # fuera de la huella de aprobación
    return {**fila, "lineas": repository.obtener_lineas_plantilla(conn, id_)}


def _huella(fila: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(fila, default=str, sort_keys=True).encode()
    ).hexdigest()


class AprobacionPlantilla:
    def preparar(
        self, conn: Connection, objetivo: Objetivo, contenido: dict, hoy: date
    ) -> Plan:
        from app.modules.contabilidad.service import obtener_fecha_contable_actual

        fila = _pendiente(conn, objetivo)
        if fila["CreadoPor"] != contenido.get("creador"):
            raise problema(
                403, "SIN_PERMISO", "Solo el creador puede enviar esta version."
            )
        if fila["VigenciaDesde"] <= obtener_fecha_contable_actual(conn)["fecha"]:
            raise problema(
                409,
                "VIGENCIA_INVALIDA",
                "La vigencia debe iniciar despues del dia contable actual.",
            )
        propuesta = {
            "idPlantillaAsiento": _id_objetivo(objetivo),
            "vigenciaDesde": fila["VigenciaDesde"].isoformat(),
        }
        return Plan(
            propuesta,
            {"estado": "Pendiente"},
            {**propuesta, "estado": "Programada"},
            _huella(fila),
        )

    def version(self, conn: Connection, objetivo: Objetivo) -> str:
        return _huella(_pendiente(conn, objetivo))

    def aplicar(
        self,
        conn: Connection,
        objetivo: Objetivo,
        contenido: dict,
        solicitante: str,
        id_solicitud: int,
    ) -> None:
        raise RuntimeError("La plantilla requiere un aprobador autenticado.")


def _aplicar_con_aprobador(
    conn: Connection, objetivo: Objetivo, aprobador: int
) -> None:
    from app.modules.contabilidad.service import obtener_fecha_contable_actual

    confirmar_aprobacion(
        conn,
        _id_objetivo(objetivo),
        aprobador,
        obtener_fecha_contable_actual(conn)["fecha"],
    )


OPERACION_PLANTILLA = Operacion(
    "CON-PLANTILLA",
    "PlantillaAsiento",
    "cooperativa",
    # Igual que Seguridad.TransaccionesInterfaz (migración seguridad 202611291500)
    frozenset({"CONTADOR", "ADMIN", "SUPERVISOR"}),
    "con-plantilla-aprobar",
    AprobacionPlantilla(),
    tabla_auditada="Contabilidad.PlantillaAsiento",
    evento_ejecucion="CON_PLANTILLA_PROGRAMADA",
    solicitud_directa=False,
    permiso_ejecucion="con-plantilla-editar",
    aplicar_con_aprobador=_aplicar_con_aprobador,
    solicitud_unica=True,
)


@router.post(
    "/tipos-asiento/{id_tipo}/plantillas",
    status_code=202,
    response_model=VersionSolicitada,
    operation_id="crear_api_v1_contabilidad_tipos_asiento__id_tipo__plantillas_post",
    description=(
        "Crea y envía una versión pendiente a E0-08. Para el alta inicial envíe "
        "codigoPlantilla, idConceptoContable y soloPrimeraVersion=true. El tipo "
        "automático y el concepto deben estar activos. CUENTAS_RETENCION_PAGO exige "
        "dos líneas sobre PRINCIPAL, ambas sin cuenta fija. Se requiere un aprobador "
        "distinto con con-plantilla-aprobar. Para corregir APORTE_REDENCION_CAJA, "
        "indique su código de familia y el identificador del concepto activo homónimo."
    ),
)
def crear_y_solicitar(
    conn: Db,
    id_tipo: IdContable,
    datos: Version,
    id_interno: IdInterno,
    usuario: UsuarioActual,
    request: Request,
) -> dict[str, int]:
    from app.modules.aprobaciones import router as aprobaciones
    from app.modules.contabilidad.service import obtener_fecha_contable_actual

    actor = aprobaciones.actual(usuario)
    ambito = ambito_boveda(datos.codigoPlantilla or "")
    actor.alcance(ambito[0] if ambito else None)
    aprobaciones.servicio().puede_solicitar(
        actor, OPERACION_PLANTILLA, Objetivo("PlantillaAsiento", "", None)
    )
    if actor.id_interno != exigir_id_interno(id_interno):
        raise problema(403, "SIN_PERMISO", "La identidad del creador no coincide.")
    with conn.begin():
        if datos.vigenciaDesde <= obtener_fecha_contable_actual(conn)["fecha"]:
            raise problema(
                409,
                "VIGENCIA_INVALIDA",
                "La vigencia debe iniciar despues del dia contable actual.",
            )
    with auditar(
        "CON_PLANTILLA_CREADA",
        "Contabilidad.PlantillaAsiento",
        usuario,
        ip_cliente(request.scope),
        f"tipo_asiento={id_tipo}",
    ) as registro:
        creada = crear(conn, id_tipo, datos, id_interno, registro)
    return _enviar(conn, creada["idPlantillaAsiento"], usuario, request, actor)


def _enviar(
    conn: Connection,
    id_plantilla: int,
    usuario: UsuarioActual,
    request: Request,
    actor: Actor,
) -> dict[str, int]:
    from app.modules.aprobaciones import router as aprobaciones
    from app.modules.contabilidad.service import ahora_ecuador

    with conn.begin():
        codigo = conn.scalar(
            text("""
            SELECT CodigoPlantilla FROM Contabilidad.PlantillaAsiento WHERE IdPlantillaAsiento=:id
        """),
            {"id": id_plantilla},
        )
    if codigo is None:
        raise problema(404, "PLANTILLA_NO_DEFINIDA", "La plantilla no existe.")
    ambito = ambito_boveda(codigo)
    id_solicitud = aprobaciones.servicio().solicitar(
        actor,
        OPERACION_PLANTILLA.codigo,
        Objetivo(
            OPERACION_PLANTILLA.tipo_objetivo,
            str(id_plantilla),
            ambito[0] if ambito else None,
        ),
        {"creador": actor.id_interno},
        ahora_ecuador().date(),
        aprobaciones.contexto(request, usuario),
    )
    return {"idPlantillaAsiento": id_plantilla, "idSolicitud": id_solicitud}


@router.post(
    "/plantillas/{id_plantilla}/solicitudes",
    status_code=202,
    response_model=VersionSolicitada,
)
def enviar_pendiente(
    conn: Db, id_plantilla: IdContable, usuario: UsuarioActual, request: Request
) -> dict[str, int]:
    from app.modules.aprobaciones import router as aprobaciones

    return _enviar(conn, id_plantilla, usuario, request, aprobaciones.actual(usuario))
