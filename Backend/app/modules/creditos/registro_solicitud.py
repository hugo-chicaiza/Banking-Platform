from datetime import date
from decimal import Decimal
from json import dumps
from typing import Annotated

from fastapi import HTTPException
from pydantic import ConfigDict, Field, StringConstraints
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel, ValidarDecimal
from app.core.database.db import get_engine
from app.core.database.entidad import ENTIDAD_SQL, declarar_recurso
from app.modules.clientes.habilitacion import cliente_habilitado
from app.modules.contabilidad.service import obtener_fecha_contable_actual
from app.modules.creditos import (
    buro,
    consentimiento_seguro,
    garantes,
    plan_versionado,
    service,
    situacion,
)
from app.modules.creditos.configuracion_schemas import Condiciones
from app.modules.creditos.schemas import SimulacionRequest, SistemaAmortizacion
from app.modules.organizacion import socios
from app.modules.parametros.service import hoy
from app.modules.productos import requisitos_aportes

Id = Annotated[int, Field(strict=True, gt=0, le=2147483647)]
Motivo = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)
]


class NuevaSolicitud(CamelModel):
    model_config = ConfigDict(extra="forbid")

    id_cliente: Id
    id_garante: Id | None = None
    id_sub_producto: Id
    id_cuenta_destino: Id
    monto: Annotated[
        Decimal, Field(gt=0, max_digits=18, decimal_places=2), ValidarDecimal
    ]
    plazo_meses: Annotated[int, Field(strict=True, gt=0, le=600)]
    sistema_amortizacion: SistemaAmortizacion
    proposito: Motivo
    consiente_consulta_buro: Annotated[bool, Field(strict=True)]
    declara_licitud_fondos: Annotated[bool, Field(strict=True)]
    consentimiento_seguro: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = (
        None
    )


_CLIENTE = text("""
    SELECT Identificacion FROM Clientes.Cliente WITH (UPDLOCK,HOLDLOCK)
    WHERE IdCliente=:cliente AND (CAST(:agencia AS char(3)) IS NULL OR IdAgenciaRegistro=:agencia)
""")
_OPERADOR = text(
    "SELECT Cedula, AgenciaID FROM Organizacion.Usuarios WHERE UsuarioID=:actor AND Estado='Activo'"
)
_PRODUCTO = text("""
    SELECT p.IdTipoCredito, p.IdProducto
    FROM ProductosFinancieros.SubProducto s WITH (HOLDLOCK)
    JOIN ProductosFinancieros.Producto p WITH (HOLDLOCK) ON p.IdProducto=s.IdProducto
    WHERE s.IdSubProducto=:subproducto AND s.Estado='A' AND s.EstadoSubProducto='Activo'
      AND p.TipoProducto='Credito' AND p.Estado='A' AND p.IdTipoCredito IS NOT NULL
""")
_CUENTA = text("""
    SELECT 1 FROM Cuentas.Cuenta c WITH (HOLDLOCK)
    JOIN ProductosFinancieros.Producto p WITH (HOLDLOCK) ON p.IdProducto=c.IdProducto
    WHERE c.IdCuenta=:cuenta AND c.IdCliente=:cliente AND c.Estado='Activa'
      AND p.TipoProducto='Cuenta' AND p.TipoCuenta='Ahorro'
""")
_ABIERTA = text("""
    SELECT TOP (1) 1 FROM Credito.CreditoSolicitud
    WHERE IdCliente=:cliente AND IdSubProducto=:subproducto
      AND Estado IN ('REGISTRADA','REVISION_MANUAL','APROBADA')
""")
_INSERTAR = text("""
    DECLARE @nocount bit = CASE WHEN (512 & @@OPTIONS)=512 THEN 1 ELSE 0 END;
    SET NOCOUNT ON;
    DECLARE @solicitud TABLE (Id bigint);
    INSERT Credito.CreditoSolicitud
        (NumeroSolicitud, IdCliente, IdTipoCredito, IdProducto, IdSubProducto, IdAgencia,
         IdCanal, IdSituacion, IdReporteBuro, Monto, PlazoMeses, SistemaAmortizacion,
         TasaNominalAnual, CuotaReferencial, TotalIntereses, TotalSeguros, TotalImpuestos,
         CapacidadPago, Estado, ConsienteConsultaBuro, DeclaraLicitudFondos,
         FechaSolicitud, CreadoPor, IdFechaContable, IdCuentaDestino, Proposito)
    OUTPUT INSERTED.IdSolicitud INTO @solicitud
    VALUES
        (:numero, :cliente, :tipo, :producto, :subproducto, :agencia,
         :canal, :situacion, :buro, :monto, :plazo, :sistema,
         :tasa, :cuota, :intereses, :seguros, :impuestos,
         :capacidad, 'REGISTRADA', 1, 1, :fecha, :actor, :fecha_contable, :cuenta, :proposito);
    IF @nocount=0 SET NOCOUNT OFF;
    SELECT Id FROM @solicitud;
""")
_EVALUAR = text("""
    DECLARE @Resultado varchar(20), @Motivo nvarchar(500);
    EXEC Credito.usp_EvaluarSolicitudCredito @IdSolicitud=:id, @EvaluadoPor=:actor, @Aplicar=0,
        @Resultado=@Resultado OUTPUT, @Motivo=@Motivo OUTPUT;
    SELECT @Resultado AS resultado, @Motivo AS motivo,
        Monto AS monto, CuotaReferencial AS cuota, CapacidadPago AS capacidad,
        TasaNominalAnual AS tasa
    FROM Credito.CreditoSolicitud WHERE IdSolicitud=:id;
""")
_RESOLVER = text("""
    UPDATE Credito.CreditoSolicitud
    SET Estado=:estado,
        FechaResolucion=CASE WHEN :manual=0 THEN CAST(SYSDATETIMEOFFSET()
            AT TIME ZONE 'SA Pacific Standard Time' AS datetime2) END,
        TipoRevision=CASE WHEN :manual=0 THEN 'Automatica' END
    WHERE IdSolicitud=:id AND Estado='REGISTRADA'
""")
_HISTORIAL = text("""
    INSERT Credito.CreditoSolicitudHistorialEstado
        (IdSolicitud, Observacion, ModificadoPor, EstadoAnterior, EstadoNuevo, CodigoMotivo, Valores)
    VALUES (:id, :motivo, :actor, :anterior, :estado, :codigo, :valores)
""")
_NUMERO = text(f"""
    {declarar_recurso(":recurso")}
    DECLARE @Estado int;
    EXEC @Estado = sys.sp_getapplock @Resource=@recurso, @LockMode='Exclusive',
        @LockOwner='Transaction', @LockTimeout=5000;
    IF @Estado<0 THROW 57541, 'No se pudo reservar un numero de solicitud.', 1;
    SELECT COALESCE(MAX(TRY_CONVERT(bigint, SUBSTRING(NumeroSolicitud,6,15))),0)+1
    FROM Credito.CreditoSolicitud
    WHERE IdEntidad = {ENTIDAD_SQL} AND NumeroSolicitud LIKE :prefijo;
""")  # nosec B608 - solo constantes del codigo


def registrar(
    conn: Connection, datos: NuevaSolicitud, agencia: str | None, actor: int
) -> int:
    cliente = datos.id_cliente
    id_subproducto = datos.id_sub_producto
    if not datos.consiente_consulta_buro or not datos.declara_licitud_fondos:
        raise problema(
            422,
            "DECLARACIONES_REQUERIDAS",
            "Confirme el consentimiento y la licitud de fondos.",
        )
    documento = conn.execute(
        _CLIENTE, {"cliente": cliente, "agencia": agencia}
    ).scalar_one_or_none()
    if documento is None:
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "El cliente no existe.")
    with get_engine("seguridad").connect() as seguridad:
        operador = (
            seguridad.execute(_OPERADOR, {"actor": actor}).mappings().one_or_none()
        )
    if operador is None or not operador["Cedula"] or not operador["AgenciaID"]:
        raise problema(
            403,
            "OPERADOR_SIN_DATOS",
            "El operador requiere identidad y agencia registradas.",
        )
    if str(documento).strip() == str(operador["Cedula"]).strip():
        raise problema(
            403, "SOLICITUD_PROPIA", "No puede registrar su propia solicitud."
        )

    socios.exigir(conn, cliente)
    fecha = hoy()
    if not cliente_habilitado(conn, cliente, fecha).habilitado:
        raise problema(
            422, "CLIENTE_NO_HABILITADO", "El cliente no está habilitado para crédito."
        )
    try:
        financiera = situacion._situacion(conn, cliente, fecha, True)
    except HTTPException as error:
        if error.status_code != 404:
            raise
        raise problema(
            422,
            "SITUACION_FINANCIERA_REQUERIDA",
            "Falta una situación financiera vigente.",
        ) from None
    try:
        reporte = buro.exigir_reporte_vigente(conn, cliente, agencia, fecha)
    except HTTPException as error:
        if error.status_code != 404:
            raise
        raise problema(
            422, "BURO_REQUERIDO", "Falta un reporte de buró vigente."
        ) from None
    if (
        conn.execute(
            _CUENTA, {"cuenta": datos.id_cuenta_destino, "cliente": cliente}
        ).first()
        is None
    ):
        raise problema(
            422,
            "CUENTA_DESTINO_INVALIDA",
            "Seleccione una cuenta de ahorro activa del cliente.",
        )
    producto = (
        conn.execute(_PRODUCTO, {"subproducto": id_subproducto})
        .mappings()
        .one_or_none()
    )
    if producto is None:
        raise problema(
            422,
            "SUBPRODUCTO_NO_ELEGIBLE",
            "Seleccione un subproducto de crédito activo.",
        )
    faltantes = requisitos_aportes.de_producto(conn, cliente, id_subproducto, fecha)
    if faltantes:
        raise problema(
            422,
            "REQUISITO_APORTES_NO_CUMPLIDO",
            "El cliente no cumple los aportes que exige el producto.",
            bloqueos=[faltante.detalle for faltante in faltantes],
        )
    if conn.execute(
        _ABIERTA, {"cliente": cliente, "subproducto": id_subproducto}
    ).first():
        raise problema(
            409,
            "SOLICITUD_ABIERTA",
            "Ya existe una solicitud abierta para ese subproducto.",
        )

    calendario = obtener_fecha_contable_actual(conn)
    dia_contable = calendario["fecha"]
    plan = service.simular(
        conn,
        SimulacionRequest.model_validate(
            {
                "idTipoCredito": producto["IdTipoCredito"],
                "idSubProducto": id_subproducto,
                "monto": datos.monto,
                "plazoMeses": datos.plazo_meses,
                "sistemaAmortizacion": datos.sistema_amortizacion,
            }
        ),
        hoy=dia_contable,
        agencia=agencia or operador["AgenciaID"],
    )
    seguro = plan.condiciones_seguro
    if seguro is not None and datos.consentimiento_seguro != seguro.huella:
        raise problema(
            409,
            "CONSENTIMIENTO_SEGURO_REQUERIDO",
            "Vuelva a simular y acepte las condiciones vigentes del seguro.",
        )
    canal = conn.execute(
        text("SELECT IdCanal FROM Canal.Canal WHERE CodigoCanal='VENT' AND Estado='A'")
    ).scalar_one_or_none()
    if canal is None:
        raise problema(
            503, "CANAL_NO_DISPONIBLE", "El canal de atención no está activo."
        )
    prefijo = f"{dia_contable.year:04d}-"
    consecutivo = conn.execute(
        _NUMERO, {"recurso": f"Credito.Solicitud:{prefijo}", "prefijo": prefijo + "%"}
    ).scalar_one()
    id_solicitud = conn.execute(
        _INSERTAR,
        {
            "numero": f"{prefijo}{consecutivo:07d}",
            "cliente": cliente,
            "tipo": producto["IdTipoCredito"],
            "producto": producto["IdProducto"],
            "subproducto": id_subproducto,
            "agencia": agencia or operador["AgenciaID"],
            "canal": canal,
            "situacion": financiera.id_situacion,
            "buro": reporte.id_reporte,
            "monto": datos.monto,
            "plazo": datos.plazo_meses,
            "sistema": datos.sistema_amortizacion.value,
            "tasa": plan.tasa_nominal_anual,
            "cuota": plan.cuota_referencial,
            "intereses": plan.total_intereses,
            "seguros": plan.total_seguros,
            "impuestos": plan.total_impuestos,
            "capacidad": financiera.capacidad_pago,
            "fecha": fecha,
            "actor": actor,
            "fecha_contable": calendario["id_fecha_contable"],
            "cuenta": datos.id_cuenta_destino,
            "proposito": datos.proposito,
        },
    ).scalar_one()
    if seguro is not None:
        conn.execute(
            text("""
                INSERT Credito.ConsentimientoSeguroSolicitud
                    (IdSolicitud,Huella,Condiciones,RegistradoPor)
                VALUES(:id,:huella,:condiciones,:actor)
            """),
            {
                "id": id_solicitud,
                "huella": seguro.huella,
                "condiciones": seguro.model_dump_json(),
                "actor": actor,
            },
        )
    estado = evaluar(
        conn,
        id_solicitud,
        actor,
        dia_contable,
        service._reglas(conn, id_subproducto, dia_contable),
        id_garante=datos.id_garante,
    )
    if estado != "RECHAZADA" and datos.id_garante is not None:
        garantes.vincular(conn, id_solicitud, datos.id_garante, agencia)
    if estado == "APROBADA":
        version = plan_versionado.guardar_plan(conn, id_solicitud, plan, dia_contable)
        if seguro is not None:
            consentimiento_seguro.vincular(conn, id_solicitud, version, seguro)
        conn.execute(
            text(
                "UPDATE Credito.CreditoSolicitud SET InicioVigenciaAprobacion=:fecha WHERE IdSolicitud=:id"
            ),
            {"id": id_solicitud, "fecha": dia_contable},
        )
    return id_solicitud


def evaluar(
    conn: Connection,
    id_solicitud: int,
    actor: int,
    fecha: date,
    condiciones: Condiciones | None,
    *,
    id_garante: int | None = None,
) -> str:
    resultado = (
        conn.execute(_EVALUAR, {"id": id_solicitud, "actor": actor}).mappings().one()
    )
    estado = resultado["resultado"]
    if estado not in {"APROBADA", "RECHAZADA", "REVISION_MANUAL"}:
        raise problema(
            503,
            "EVALUACION_NO_DISPONIBLE",
            "El evaluador no devolvió un resultado válido.",
        )
    parametros = conn.execute(
        text(
            "SELECT Clave,Valor FROM Credito.fn_PoliticaVigente(:fecha) WHERE Valor IS NOT NULL"
        ),
        {"fecha": fecha},
    ).all()
    politica = {clave: str(valor) for clave, valor in parametros}
    cuota, capacidad = resultado["cuota"], resultado["capacidad"]
    porcentaje = cuota * 100 / capacidad if capacidad > 0 else None
    motivos = {
        "La cuota supera el porcentaje permitido de la capacidad de pago.": "CUOTA_INGRESO_MAX",
        "El monto requiere revisión manual.": "MONTO_REVISION_MANUAL",
        "El score de buró es menor al mínimo.": "SCORE_MINIMO",
        "El solicitante no cumple la edad mínima.": "EDAD_MINIMA",
    }
    motivo = resultado["motivo"]
    codigo = motivos.get(motivo, f"EVALUACION_{estado}")
    if estado != "RECHAZADA":
        if "CUOTA_INGRESO_MAX" not in politica:
            raise problema(
                503,
                "POLITICA_CAPACIDAD_NO_CONFIGURADA",
                "Falta el límite vigente de cuota sobre capacidad.",
            )
        if capacidad <= 0 or cuota * 100 > capacidad * Decimal(
            politica["CUOTA_INGRESO_MAX"]
        ):
            estado, codigo = "RECHAZADA", "CUOTA_INGRESO_MAX"
            motivo = "La cuota supera el porcentaje permitido de la capacidad de pago."
        elif condiciones is None or condiciones.garante_personal is None:
            raise problema(
                422,
                "POLITICA_GARANTE_NO_CONFIGURADA",
                "Defina y apruebe la regla de garante del subproducto.",
            )
        elif id_garante is None and condiciones.exige_garante(
            resultado["monto"], cuota, capacidad
        ):
            raise problema(
                422,
                "GARANTE_REQUERIDO",
                "La política vigente exige un garante válido para esta solicitud.",
            )
    conn.execute(
        _RESOLVER,
        {
            "estado": estado,
            "manual": int(estado == "REVISION_MANUAL"),
            "id": id_solicitud,
        },
    )
    conn.execute(
        _HISTORIAL,
        {
            "id": id_solicitud,
            "actor": actor,
            "anterior": "REGISTRADA",
            "estado": estado,
            "codigo": codigo,
            "motivo": motivo[:500],
            "valores": dumps(
                {
                    "politica": politica,
                    "cuota": str(cuota),
                    "capacidad": str(capacidad),
                    "monto": str(resultado["monto"]),
                    "tasa": str(resultado["tasa"]),
                    "idGarante": id_garante if estado != "RECHAZADA" else None,
                    "reglaGarante": condiciones.model_dump(mode="json", by_alias=True)
                    if condiciones is not None
                    else None,
                    "porcentajeCuotaCapacidad": str(porcentaje)
                    if porcentaje is not None
                    else None,
                }
            ),
        },
    )
    return estado
