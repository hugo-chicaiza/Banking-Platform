from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.modules.clientes import documentos_identidad, service
from app.modules.clientes.habilitacion import consentimiento_registrado
from app.modules.clientes.schemas import ConsultaDocumentoBody
from app.modules.creditos.garantes_schemas import GaranteCreate, validar_vinculo
from app.modules.parametros import general
from app.modules.parametros.service import hoy

_CLIENTE = text("""
    SELECT Identificacion, Nombres, Apellidos, FechaNacimiento, TelefonoCelular, Email
    FROM Clientes.Cliente WITH (HOLDLOCK)
    WHERE IdCliente=:cliente AND TipoCliente='Natural' AND Estado='Activo'
        AND (CAST(:agencia AS char(3)) IS NULL OR IdAgenciaRegistro=:agencia)
""")
_REGISTRAR = text("""
    INSERT Credito.Garante (IdCliente, Identificacion, Nombres, Apellidos, TelefonoCelular, Email,
        IngresoMensual, EsExterno, CodigoTipoDocumento, FechaNacimiento, FechaConsentimiento, IdAgenciaRegistro)
    OUTPUT INSERTED.IdGarante
    VALUES (:cliente,:documento,:nombres,:apellidos,:telefono,:email,:ingreso,:externo,:tipo,
        :nacimiento,CASE WHEN :externo=1 THEN SYSUTCDATETIME() END,:agencia)
""")
_SOLICITUD = text("""
    SELECT s.IdCliente,s.Estado,c.Identificacion
    FROM Credito.CreditoSolicitud s WITH (UPDLOCK,HOLDLOCK)
    JOIN Clientes.Cliente c WITH (HOLDLOCK) ON c.IdCliente=s.IdCliente
    WHERE s.IdSolicitud=:solicitud AND (CAST(:agencia AS char(3)) IS NULL OR s.IdAgencia=:agencia)
""")
_GARANTE = text("""
    SELECT g.IdCliente,g.Identificacion,
        CASE WHEN g.EsExterno=1 THEN g.FechaNacimiento ELSE c.FechaNacimiento END AS Nacimiento,
        CASE WHEN g.EsExterno=1 THEN g.FechaConsentimiento ELSE c.FechaConsentimiento END AS Consentimiento,
        CASE WHEN g.EsExterno=1 THEN 1 ELSE c.ConsentimientoDatos END AS Aceptado,
        g.EsExterno,c.Estado AS EstadoCliente
    FROM Credito.Garante g WITH (UPDLOCK,HOLDLOCK)
    LEFT JOIN Clientes.Cliente c WITH (HOLDLOCK) ON c.IdCliente=g.IdCliente
    WHERE g.IdGarante=:garante
        AND (CAST(:agencia AS char(3)) IS NULL OR COALESCE(g.IdAgenciaRegistro,c.IdAgenciaRegistro)=:agencia)
""")
# Tras unir dos fichas una persona puede tener dos registros de garante: cuentan juntos.
_CREDITOS_VIGENTES = text("""
    WITH persona AS (
        SELECT otro.IdGarante FROM Credito.Garante AS propio
        JOIN Credito.Garante AS otro
          ON otro.IdGarante=propio.IdGarante OR otro.IdCliente=propio.IdCliente
        WHERE propio.IdGarante=:garante
    )
    SELECT COUNT_BIG(*) FROM Credito.CreditoSolicitud s
    WHERE s.Estado IN ('REGISTRADA','REVISION_MANUAL','APROBADA','DESEMBOLSADA')
      AND (
        s.Estado<>'DESEMBOLSADA' OR NOT EXISTS (
            SELECT 1 FROM Credito.CreditoDesembolso d
            WHERE d.IdSolicitud=s.IdSolicitud AND d.Estado='REVERSADO'
              AND NOT EXISTS (
                SELECT 1 FROM Credito.CreditoDesembolso activo
                WHERE activo.IdSolicitud=s.IdSolicitud AND activo.Estado='DESEMBOLSADO'
              )
        )
      )
      AND (
        EXISTS (SELECT 1 FROM Credito.CreditoGarante g
            JOIN persona p ON p.IdGarante=g.IdGarante
            WHERE g.IdSolicitud=s.IdSolicitud AND g.Estado='Activo')
        OR (s.IdGarante IN (SELECT IdGarante FROM persona) AND NOT EXISTS (
            SELECT 1 FROM Credito.CreditoGarante g
            WHERE g.IdSolicitud=s.IdSolicitud AND g.IdGarante=s.IdGarante
        ))
      )
""")
_YA_VINCULADO = text("""
    SELECT 1 FROM Credito.CreditoGarante AS v
    JOIN Credito.Garante AS otro ON otro.IdGarante=v.IdGarante
    JOIN Credito.Garante AS propio ON propio.IdGarante=:garante
        AND (otro.IdGarante=propio.IdGarante OR otro.IdCliente=propio.IdCliente)
    WHERE v.IdSolicitud=:solicitud
""")


def _equivalente(documento: str) -> str:
    """Cédula y RUC «cédula + 001» son la misma persona; los demás, el mismo número."""
    if not service.validar_cedula_ecuatoriana(documento[:10])[0]:
        return documento
    if len(documento) == 10:
        return documento + "001"
    return documento[:10] if documento[10:] == "001" else documento


def registrar(conn: Connection, datos: GaranteCreate, agencia: str | None) -> int:
    datos.validar_origen()
    if datos.es_externo:
        if not datos.consentimiento_datos:
            raise problema(
                422,
                "CONSENTIMIENTO_GARANTE_REQUERIDO",
                "Registre el consentimiento del garante externo.",
            )
        documento = (datos.identificacion or "").upper()
        tipo = datos.tipo_documento
        consulta = ConsultaDocumentoBody(
            tipo_documento=tipo or "",
            numero=documento,
            codigo_pais_emision=datos.codigo_pais_emision,
            tipo_cliente="Natural",
        )
        fecha = hoy()
        documentos_identidad.validar(conn, consulta)
        if not documentos_identidad.tipo_vigente(conn, consulta.tipo_documento, fecha):
            raise problema(422, "DOCUMENTO_INVALIDO", "El tipo no está vigente.")
        # El mismo bloqueo que toma el alta de clientes: la persona queda como garante o
        # como cliente, nunca en dos registros sueltos (CLI-I02.2).
        documentos_identidad.bloquear_identidad(conn, consulta)
        ficha = documentos_identidad.buscar(
            conn, consulta, fecha, requiere_vencimiento=False
        )
        # Un documento anulado no identifica a la ficha que lo tuvo por error
        es_cliente = ficha.existe and ficha.estado_documento != "ANULADO"
        nombres, apellidos = datos.nombres, datos.apellidos
        nacimiento, telefono, email = (
            datos.fecha_nacimiento,
            datos.telefono_celular,
            datos.email,
        )
    else:
        cliente = (
            conn.execute(_CLIENTE, {"cliente": datos.id_cliente, "agencia": agencia})
            .mappings()
            .one_or_none()
        )
        if cliente is None:
            raise problema(
                404, "CLIENTE_NO_ENCONTRADO", "El cliente no está disponible."
            )
        documento = str(cliente["Identificacion"]).strip().upper()
        nombres, apellidos = cliente["Nombres"], cliente["Apellidos"]
        nacimiento, telefono, email = (
            cliente["FechaNacimiento"],
            cliente["TelefonoCelular"],
            cliente["Email"],
        )
        tipo, es_cliente = None, False
    if not telefono or not nombres or len(documento) > 13:
        raise problema(
            422,
            "DATOS_GARANTE_REQUERIDOS",
            "Verifique el documento, nombre y teléfono del garante.",
        )
    if es_cliente:
        raise problema(
            422,
            "GARANTE_CLIENTE_EXISTENTE",
            "Registre al garante desde su ficha de cliente.",
        )
    repetido = conn.execute(
        text("""
            SELECT 1 FROM Credito.Garante WITH (UPDLOCK,HOLDLOCK)
            WHERE Identificacion IN (:doc,:equivalente)
            UNION ALL
            SELECT 1 FROM Credito.Garante WITH (UPDLOCK,HOLDLOCK)
            WHERE IdCliente=:cliente
        """),
        {
            "doc": documento,
            "equivalente": documento if tipo == "PAS" else _equivalente(documento),
            "cliente": datos.id_cliente,
        },
    ).first()
    if repetido:
        raise problema(
            409, "GARANTE_DUPLICADO", "Ya existe un garante con esa identificación."
        )
    return conn.execute(
        _REGISTRAR,
        {
            "cliente": datos.id_cliente,
            "documento": documento,
            "nombres": nombres,
            "apellidos": apellidos,
            "telefono": telefono,
            "email": email,
            "ingreso": datos.ingreso_mensual,
            "externo": int(datos.es_externo),
            "tipo": tipo,
            "nacimiento": nacimiento,
            "agencia": agencia,
        },
    ).scalar_one()


def vincular(
    conn: Connection, solicitud: int, garante: int, agencia: str | None
) -> None:
    args = {"solicitud": solicitud, "garante": garante, "agencia": agencia}
    deudor = conn.execute(_SOLICITUD, args).mappings().one_or_none()
    if deudor is None:
        raise problema(404, "SOLICITUD_NO_ENCONTRADA", "La solicitud no existe.")
    if deudor["Estado"] not in {"REGISTRADA", "REVISION_MANUAL", "APROBADA"}:
        raise problema(
            409,
            "SOLICITUD_NO_VINCULABLE",
            "La solicitud no admite garantes en su estado actual.",
        )
    datos = conn.execute(_GARANTE, args).mappings().one_or_none()
    if datos is None:
        raise problema(404, "GARANTE_NO_ENCONTRADO", "El garante no existe.")
    if not datos["EsExterno"] and datos["EstadoCliente"] != "Activo":
        raise problema(
            422, "GARANTE_CLIENTE_INACTIVO", "El cliente garante debe estar activo."
        )
    if conn.execute(
        _YA_VINCULADO,
        args,
    ).first():
        raise problema(
            409, "GARANTE_YA_VINCULADO", "El garante ya está vinculado a la solicitud."
        )
    fecha = hoy()
    maximo = general.valor(conn, "CRE_GARANTE_MAX_CREDITOS", fecha)
    if type(maximo) is not int or maximo < 0:
        raise problema(
            503,
            "LIMITE_GARANTE_INVALIDO",
            "No se puede verificar el límite de créditos del garante.",
        )
    vigentes = conn.execute(_CREDITOS_VIGENTES, {"garante": garante}).scalar_one()
    if datos["Nacimiento"] is None:
        raise problema(
            422,
            "NACIMIENTO_GARANTE_REQUERIDO",
            "Registre la fecha de nacimiento del garante.",
        )
    validar_vinculo(
        mismo_deudor=datos["IdCliente"] == deudor["IdCliente"]
        or str(datos["Identificacion"]).strip().upper()
        == str(deudor["Identificacion"]).strip().upper(),
        nacimiento=datos["Nacimiento"],
        hoy=fecha,
        consentimiento_vigente=consentimiento_registrado(
            datos["Aceptado"], datos["Consentimiento"], fecha
        ),
        creditos_vigentes=vigentes,
        max_creditos=maximo,
    )
    conn.execute(
        text("""
        INSERT Credito.CreditoGarante (IdSolicitud, IdGarante) VALUES (:solicitud,:garante)
    """),
        args,
    )
