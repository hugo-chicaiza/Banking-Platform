from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Connection, bindparam, text

from app.core.api.errors import problema
from app.modules.catalogos import vigencia_ubicaciones, vigencias
from app.modules.clientes.parecidos import numero_nacional, patrones_sonido
from app.modules.clientes.schemas import ClienteCreate
from app.modules.parametros.service import hoy

if TYPE_CHECKING:
    from app.modules.clientes.tutores import ClienteAlta, ClienteAltaEmpresarial

CAMPOS_EDICION_CLIENTE = {
    "nombres": "Nombres",
    "apellidos": "Apellidos",
    "razon_social": "RazonSocial",
    "nombre_comercial": "NombreComercial",
    "id_actividad_economica": "IdActividadEconomica",
    "estado_civil": "EstadoCivil",
    "telefono_convencional": "TelefonoConvencional",
    "telefono_celular": "TelefonoCelular",
    "email": "Email",
}


def observaciones_cambio(valor_anterior: Any, valor_nuevo: Any, motivo: str) -> str:
    """JSON ASCII: len coincide con bytes de VARCHAR; nunca se trunca."""
    valor = json.dumps(
        {
            "v": 1,
            "valorAnterior": valor_anterior,
            "valorNuevo": valor_nuevo,
            "motivo": motivo,
        },
        ensure_ascii=True,
        separators=(",", ":"),
    )
    if len(valor) > 500:
        raise problema(
            422,
            "AUDITORIA_EXCEDE_LIMITE",
            "El cambio y su motivo exceden la capacidad del historial.",
        )
    return valor


def _rows(
    conn: Connection, sql: str, params: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(text(sql), params or {}).mappings()]


def _one(
    conn: Connection, sql: str, params: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    rows = _rows(conn, sql, params)
    return rows[0] if rows else None


def ficha_vigente(conn: Connection, id_cliente: int) -> int | None:
    """La ficha que quedó en lugar de una unida a otra; None si no se ha unido."""
    return conn.execute(
        text("""
        WITH cadena AS (
            SELECT IdClientePrincipal, 1 AS Paso FROM Clientes.PersonaFusion
            WHERE IdClienteRepetido = :id_cliente
            UNION ALL
            SELECT f.IdClientePrincipal, c.Paso + 1 FROM Clientes.PersonaFusion AS f
            JOIN cadena AS c ON c.IdClientePrincipal = f.IdClienteRepetido
        )
        SELECT TOP (1) IdClientePrincipal FROM cadena ORDER BY Paso DESC
        """),
        {"id_cliente": id_cliente},
    ).scalar_one_or_none()


def fichas_unidas(conn: Connection, id_cliente: int) -> list[int]:
    """Las fichas cerradas que terminaron en esta, también las que llegaron por otra."""
    return list(
        conn.execute(
            text("""
            WITH unidas AS (
                SELECT IdClienteRepetido FROM Clientes.PersonaFusion
                WHERE IdClientePrincipal = :id_cliente
                UNION ALL
                SELECT f.IdClienteRepetido FROM Clientes.PersonaFusion AS f
                JOIN unidas AS u ON u.IdClienteRepetido = f.IdClientePrincipal
            )
            SELECT IdClienteRepetido FROM unidas ORDER BY IdClienteRepetido
            """),
            {"id_cliente": id_cliente},
        ).scalars()
    )


def obtener_cliente_por_identificacion(
    conn: Connection, identificacion: str
) -> dict[str, Any] | None:
    """Busca un cliente por su número de identificación.

    Devuelve {id_cliente, estado, tipo_cliente, tipo_documento} o None si no existe. Si la
    ficha se unió a otra, devuelve la vigente.
    """
    resultado = conn.execute(
        text("""
        SELECT IdCliente AS id_cliente, Estado AS estado,
               TipoCliente AS tipo_cliente, TipoDocumento AS tipo_documento
        FROM Clientes.Cliente
        WHERE Identificacion = :identificacion
        ORDER BY IdCliente
        """),
        {"identificacion": identificacion},
    )
    with resultado:
        filas = resultado.mappings().fetchmany(2)
    if len(filas) > 1:
        from app.core.api.errors import problema

        raise problema(
            409,
            "DOCUMENTO_AMBIGUO",
            "Usa el tipo y el país emisor para consultar el documento.",
        )
    if not filas:
        return None
    cliente = dict(filas[0])
    if cliente["estado"] == "Eliminado":
        vigente = ficha_vigente(conn, cliente["id_cliente"])
        tipos = obtener_cliente_tipos(conn, vigente) if vigente is not None else None
        if tipos is not None:
            return {**tipos, "id_cliente": vigente}
    return cliente


def obtener_cliente_tipos(conn: Connection, id_cliente: int) -> dict[str, Any] | None:
    """Retorna TipoCliente y TipoDocumento de un cliente."""
    return _one(
        conn,
        """
        SELECT TipoCliente   AS tipo_cliente,
               TipoDocumento AS tipo_documento,
               Estado        AS estado
        FROM Clientes.Cliente
        WHERE IdCliente = :id_cliente
        """,
        {"id_cliente": id_cliente},
    )


def existe_pais(conn: Connection, codigo_pais: str) -> bool:
    """Valida el país que se va a asignar a un cliente o documento."""
    if vigencias.instalada(conn, "Catalogo.Paises"):
        return vigencia_ubicaciones.pais_seleccionable(conn, codigo_pais)
    return (
        _one(
            conn,
            """
            SELECT 1 AS existe
            FROM Catalogo.Paises
            WHERE CodigoPais = :codigo_pais
            """,
            {"codigo_pais": codigo_pais},
        )
        is not None
    )


def existe_ciudad(conn: Connection, id_ciudad: int, codigo_pais: str) -> bool:
    """Valida la ciudad que se va a asignar a una dirección."""
    if vigencias.instalada(conn, "Catalogo.Ciudad"):
        return vigencia_ubicaciones.ciudad_seleccionable(conn, id_ciudad, codigo_pais)
    return (
        _one(
            conn,
            """
            SELECT 1 AS existe
            FROM Catalogo.Ciudad
            WHERE IdCiudad = :id_ciudad AND CodigoPais = :codigo_pais
            """,
            {"id_ciudad": id_ciudad, "codigo_pais": codigo_pais},
        )
        is not None
    )


def existe_actividad_economica(conn: Connection, id_actividad: int) -> bool:
    """Verifica que la actividad exista y se pueda asignar: una división CIIU (nivel 2) o una
    actividad anterior sin nivel. Una sección CIIU (nivel 1) solo agrupa."""
    return (
        _one(
            conn,
            """
            SELECT 1 AS existe
            FROM Catalogo.ActividadEconomica AS a
            LEFT JOIN Catalogo.ActividadEconomica AS s
                ON s.IdActividadEconomica = a.IdActividadPadre
            WHERE a.IdActividadEconomica = :id_actividad
              AND a.Estado = 'A' AND (a.Nivel = 2 OR a.Nivel IS NULL)
              AND a.VigenciaDesde <= :fecha
              AND (a.VigenciaHasta IS NULL OR a.VigenciaHasta >= :fecha)
              AND (a.Nivel IS NULL OR (s.Estado = 'A' AND s.VigenciaDesde <= :fecha
                   AND (s.VigenciaHasta IS NULL OR s.VigenciaHasta >= :fecha)))
            """,
            {"id_actividad": id_actividad, "fecha": hoy()},
        )
        is not None
    )


def crear_cliente(
    conn: Connection,
    payload: ClienteCreate | ClienteAlta | ClienteAltaEmpresarial,
    creado_por: int,
    direccion_ip: str,
    id_agencia: str | None = None,
) -> dict[str, Any]:
    """Inserta Cliente, Dirección principal y ClientesHis en una sola transacción."""
    ahora = datetime.now(UTC)
    estado_inicial = "Pendiente"

    # 1. Insertar Clientes.Cliente
    datos_cliente = {
        "identificacion": payload.identificacion,
        "tipo_documento": payload.tipo_documento,
        "tipo_cliente": payload.tipo_cliente,
        "nombres": payload.nombres
        if payload.nombres is not None
        else payload.razon_social,
        "apellidos": payload.apellidos,
        "razon_social": payload.razon_social,
        "nombre_comercial": payload.nombre_comercial,
        "id_actividad_economica": payload.id_actividad_economica,
        "fecha_nacimiento": payload.fecha_nacimiento,
        "genero": payload.genero,
        "estado_civil": payload.estado_civil,
        "codigo_pais_nacionalidad": payload.codigo_pais_nacionalidad,
        "telefono_convencional": payload.telefono_convencional,
        "telefono_celular": payload.telefono_celular,
        "email": payload.email,
        "consentimiento_datos": payload.consentimiento_datos,
        "fecha_consentimiento": ahora,
        "estado": estado_inicial,
        "fecha_registro": ahora,
        "creado_por": creado_por,
        "id_agencia_registro": id_agencia,
    }

    sql_cliente = """
        SET NOCOUNT ON;
        DECLARE @TblCliente TABLE (IdCliente INT);

        INSERT INTO Clientes.Cliente (
            Identificacion, TipoDocumento, TipoCliente, Nombres, Apellidos,
            RazonSocial, NombreComercial, IdActividadEconomica, FechaNacimiento,
            Genero, EstadoCivil, CodigoPaisNacionalidad, TelefonoConvencional,
            TelefonoCelular, Email, ConsentimientoDatos, FechaConsentimiento,
            Estado, FechaRegistro, CreadoPor, IdAgenciaRegistro
        )
        OUTPUT INSERTED.IdCliente INTO @TblCliente
        VALUES (
            :identificacion, :tipo_documento, :tipo_cliente, :nombres, :apellidos,
            :razon_social, :nombre_comercial, :id_actividad_economica, :fecha_nacimiento,
            :genero, :estado_civil, :codigo_pais_nacionalidad, :telefono_convencional,
            :telefono_celular, :email, :consentimiento_datos, :fecha_consentimiento,
            :estado, :fecha_registro, :creado_por, :id_agencia_registro
        );

        SELECT IdCliente AS id_cliente FROM @TblCliente;
    """
    row_cliente = _one(
        conn,
        sql_cliente,
        datos_cliente,
    )
    if not row_cliente or "id_cliente" not in row_cliente:
        raise RuntimeError("No se pudo obtener el IdCliente generado tras el INSERT.")

    id_cliente = int(row_cliente["id_cliente"])
    fecha_constitucion = getattr(payload, "fecha_constitucion", None)
    if fecha_constitucion is not None:
        conn.execute(
            text(
                "UPDATE Clientes.Cliente SET FechaConstitucion=:fecha WHERE IdCliente=:id"
            ),
            {"fecha": fecha_constitucion, "id": id_cliente},
        )
        datos_cliente["fecha_constitucion"] = fecha_constitucion

    # 2. Insertar Clientes.Direcciones
    dir_payload = payload.direccion
    datos_direccion = {
        "tipo_direccion": dir_payload.tipo_direccion,
        "codigo_pais": dir_payload.codigo_pais,
        "id_ciudad": dir_payload.id_ciudad,
        "sector": dir_payload.sector,
        "calle_direccion": dir_payload.calle_direccion,
        "referencia_ubicacion": dir_payload.referencia_ubicacion,
        "codigo_postal": dir_payload.codigo_postal,
        "es_principal": dir_payload.es_principal,
        "estado": "Activo",
    }
    sql_direccion = """
        SET NOCOUNT ON;
        DECLARE @TblDireccion TABLE (IdDireccion INT);

        INSERT INTO Clientes.Direcciones (
            IdCliente, TipoDireccion, IdCiudad, Sector,
            CalleDireccion, ReferenciaUbicacion, CodigoPostal, EsPrincipal,
            Estado, FechaRegistro, CreadoPor
        )
        OUTPUT INSERTED.IdDireccion INTO @TblDireccion
        VALUES (
            :id_cliente, :tipo_direccion, :id_ciudad, :sector,
            :calle_direccion, :referencia_ubicacion, :codigo_postal, :es_principal,
            :estado, :fecha_registro, :creado_por
        );

        SELECT IdDireccion AS id_direccion FROM @TblDireccion;
    """
    row_direccion = _one(
        conn,
        sql_direccion,
        {
            "id_cliente": id_cliente,
            **datos_direccion,
            "fecha_registro": ahora,
            "creado_por": creado_por,
        },
    )
    id_direccion = (
        int(row_direccion["id_direccion"])
        if row_direccion and "id_direccion" in row_direccion
        else 1
    )

    # 3. Insertar Clientes.ClientesHis (TipoOperacion = 'I')
    _insertar_historial(
        conn,
        id_cliente=id_cliente,
        tipo_operacion="I",
        campo="CREACION",
        valor_anterior=None,
        modificado_por=creado_por,
        direccion_ip=direccion_ip,
        observaciones="Registro inicial de cliente",
    )

    direccion_dict = {
        "id_direccion": id_direccion,
        **datos_direccion,
    }

    return {
        "id_cliente": id_cliente,
        **datos_cliente,
        "direcciones": [direccion_dict],
    }


# ---------------------------------------------------------------------------
# Helpers de auditoría
# ---------------------------------------------------------------------------


def _insertar_historial(
    conn: Connection,
    *,
    id_cliente: int,
    tipo_operacion: str,
    campo: str,
    valor_anterior: str | None,
    modificado_por: int,
    direccion_ip: str,
    observaciones: str,
) -> None:
    """Compatibilidad de los endpoints existentes con el esquema Snap_* real."""
    insertar_historial_cliente(
        conn,
        id_cliente=id_cliente,
        tipo_operacion=tipo_operacion,
        campo=campo,
        modificado_por=modificado_por,
        direccion_ip=direccion_ip,
        observaciones=(
            observaciones
            if valor_anterior is None
            else observaciones_cambio(valor_anterior, None, observaciones)
        ),
    )


def insertar_historial_cliente(
    conn: Connection,
    *,
    id_cliente: int,
    tipo_operacion: str,
    campo: str,
    modificado_por: int,
    direccion_ip: str,
    observaciones: str,
    valor_anterior: str | None = None,
    valor_nuevo: str | None = None,
    id_solicitud: int | None = None,
) -> None:
    """Misma transacción que el cliente; antes/después y solicitud desde E5-04."""
    conn.execute(
        text("""
            INSERT INTO Clientes.ClientesHis (
                IdCliente, TipoOperacion, CampoModificado,
                ModificadoPor, DireccionIP, FechaModificacion, Observaciones,
                ValorAnterior, ValorNuevo, IdSolicitud
            )
            VALUES (
                :id_cliente, :tipo_operacion, :campo,
                :modificado_por, :direccion_ip, :fecha_modificacion, :observaciones,
                :valor_anterior, :valor_nuevo, :id_solicitud
            );
        """),
        {
            "id_cliente": id_cliente,
            "tipo_operacion": tipo_operacion,
            "campo": campo,
            "modificado_por": modificado_por,
            "direccion_ip": direccion_ip,
            "fecha_modificacion": datetime.now(UTC),
            "observaciones": observaciones,
            "valor_anterior": valor_anterior,
            "valor_nuevo": valor_nuevo,
            "id_solicitud": id_solicitud,
        },
    )


# ---------------------------------------------------------------------------
# CLI-09..CLI-12 · Direcciones del cliente
# ---------------------------------------------------------------------------


def obtener_cliente_por_id(conn: Connection, id_cliente: int) -> dict[str, Any] | None:
    """Retorna {id_cliente, estado} o None si no existe."""
    return _one(
        conn,
        """
        SELECT IdCliente AS id_cliente,
               Estado    AS estado
        FROM Clientes.Cliente
        WHERE IdCliente = :id_cliente
        """,
        {"id_cliente": id_cliente},
    )


def _direcciones_por_clientes(
    conn: Connection, ids_clientes: list[int], *, solo_activas: bool
) -> list[dict[str, Any]]:
    """Carga las direcciones de toda la página en una sola consulta."""
    if not ids_clientes:
        return []
    sql = text("""
        SELECT IdCliente            AS id_cliente,
               IdDireccion          AS id_direccion,
               TipoDireccion        AS tipo_direccion,
               -- El país sale de la ciudad: Direcciones ya no tiene CodigoPais
               (SELECT c.CodigoPais FROM Catalogo.Ciudad AS c
                WHERE c.IdCiudad = Clientes.Direcciones.IdCiudad) AS codigo_pais,
               IdCiudad             AS id_ciudad,
               Sector               AS sector,
               CalleDireccion       AS calle_direccion,
               ReferenciaUbicacion  AS referencia_ubicacion,
               CodigoPostal         AS codigo_postal,
               EsPrincipal          AS es_principal,
               Estado               AS estado
        FROM Clientes.Direcciones
        WHERE IdCliente IN :ids_clientes
          AND Estado IN ('Activo', 'Inactivo', 'Eliminado')
          AND (:solo_activas = 0 OR Estado = 'Activo')
        ORDER BY IdCliente, EsPrincipal DESC, IdDireccion ASC
        """).bindparams(bindparam("ids_clientes", expanding=True))
    return [
        dict(row)
        for row in conn.execute(
            sql, {"ids_clientes": ids_clientes, "solo_activas": solo_activas}
        ).mappings()
    ]


def listar_direcciones(conn: Connection, id_cliente: int) -> list[dict[str, Any]]:
    """Incluye retiradas, sin perder su estado original ni la auditoría (CLI-09)."""
    return _direcciones_por_clientes(conn, [id_cliente], solo_activas=False)


def consultar_clientes(
    conn: Connection,
    *,
    id_cliente: int | None = None,
    nombre: str | None = None,
    identificacion: str | None = None,
    email: str | None = None,
    telefono: str | None = None,
    id_agencia_registro: str | None = None,
    tipo_cliente: str | None = None,
    estado: str | None = None,
    page: int = 1,
    page_size: int = 20,
    campo: str = "IdCliente",
    direccion: str = "asc",
    solo_direcciones_activas: bool = False,
    numero_anterior: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Consulta compartida por listado y detalle, con total aun fuera de página.

    El LEFT JOIN conserva el conteo cuando la página no contiene clientes.
    ROW_NUMBER agrega IdCliente como desempate para una paginación estable.
    Con nombre, primero van los que lo llevan tal cual y después los que suenan parecido
    (CLI-I02.4); el orden pedido se aplica dentro de cada grupo.
    """
    filas = _rows(
        conn,
        """
        WITH Filtrados AS (
            SELECT IdCliente AS id_cliente, Identificacion AS identificacion,
                   TipoDocumento AS tipo_documento, TipoCliente AS tipo_cliente,
                   Nombres AS nombres, Apellidos AS apellidos,
                   RazonSocial AS razon_social, NombreComercial AS nombre_comercial,
                   IdActividadEconomica AS id_actividad_economica,
                   FechaNacimiento AS fecha_nacimiento, FechaConstitucion AS fecha_constitucion,
                   Genero AS genero,
                   EstadoCivil AS estado_civil,
                   CodigoPaisNacionalidad AS codigo_pais_nacionalidad,
                   TelefonoConvencional AS telefono_convencional,
                   TelefonoCelular AS telefono_celular, Email AS email,
                   ConsentimientoDatos AS consentimiento_datos,
                   FechaConsentimiento AS fecha_consentimiento,
                   Estado AS estado, MotivoEstado AS motivo_estado,
                   FechaRegistro AS fecha_registro,
                   CreadoPor AS creado_por,
                   CAST(CASE WHEN EmailVerificadoPor IS NULL THEN 0 ELSE 1 END AS bit)
                       AS email_verificado,
                   FechaEmailVerificado AS fecha_email_verificado,
                   IdAgenciaRegistro AS id_agencia_registro,
                   ROW_NUMBER() OVER (ORDER BY
                       tal_cual DESC,
                       CASE WHEN :campo = 'IdCliente' AND :direccion = 'asc'
                            THEN IdCliente END ASC,
                       CASE WHEN :campo = 'IdCliente' AND :direccion = 'desc'
                            THEN IdCliente END DESC,
                       CASE WHEN :campo = 'Identificacion' AND :direccion = 'asc'
                            THEN Identificacion END ASC,
                       CASE WHEN :campo = 'Identificacion' AND :direccion = 'desc'
                            THEN Identificacion END DESC,
                       CASE WHEN :campo = 'TipoCliente' AND :direccion = 'asc'
                            THEN TipoCliente END ASC,
                       CASE WHEN :campo = 'TipoCliente' AND :direccion = 'desc'
                            THEN TipoCliente END DESC,
                       CASE WHEN :campo = 'Nombres' AND :direccion = 'asc'
                            THEN Nombres END ASC,
                       CASE WHEN :campo = 'Nombres' AND :direccion = 'desc'
                            THEN Nombres END DESC,
                       CASE WHEN :campo = 'Apellidos' AND :direccion = 'asc'
                            THEN Apellidos END ASC,
                       CASE WHEN :campo = 'Apellidos' AND :direccion = 'desc'
                            THEN Apellidos END DESC,
                       CASE WHEN :campo = 'RazonSocial' AND :direccion = 'asc'
                            THEN RazonSocial END ASC,
                       CASE WHEN :campo = 'RazonSocial' AND :direccion = 'desc'
                            THEN RazonSocial END DESC,
                       CASE WHEN :campo = 'Estado' AND :direccion = 'asc'
                            THEN Estado END ASC,
                       CASE WHEN :campo = 'Estado' AND :direccion = 'desc'
                            THEN Estado END DESC,
                       CASE WHEN :campo = 'FechaRegistro' AND :direccion = 'asc'
                            THEN FechaRegistro END ASC,
                       CASE WHEN :campo = 'FechaRegistro' AND :direccion = 'desc'
                            THEN FechaRegistro END DESC,
                       IdCliente ASC
                   ) AS numero_fila
            FROM Clientes.Cliente
            -- E5-05: inicio de cualquier palabra, sin acentos ni mayúsculas (columna
            -- NombreBusqueda en Latin1_General_CI_AI); comodines escapados.
            CROSS APPLY (
                SELECT CASE WHEN :nombre_inicio IS NULL
                              OR NombreBusqueda LIKE :nombre_inicio ESCAPE '\\'
                              OR NombreBusqueda LIKE :nombre_palabra ESCAPE '\\'
                            THEN 1 ELSE 0 END AS tal_cual
            ) AS nombre
            -- CLI-I02.4: el nombre como suena, con las reglas de parecidos.py.
            CROSS APPLY (
                SELECT REPLACE(REPLACE(REPLACE(
                  REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(
                  REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(
                  REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(
                  TRANSLATE((' ' + NombreBusqueda) COLLATE Latin1_General_BIN2,
                    'ÁÀÂÄÃÉÈÊËÍÌÎÏÓÒÔÖÕÚÙÛÜÑÇZVWY$%_[]^.,-/&()''',
                    'AAAAAEEEEIIIIOOOOOUUUUNSSBBI              ')
                  , 'CHR', 'KR'), 'CH', '$'), 'PH', 'F'), 'H', '')
                  , 'QU', 'K'), 'Q', 'K'), 'LL', 'I'), 'CE', 'SE')
                  , 'CI', 'SI'), 'C', 'K'), 'GE', 'JE'), 'GI', 'JI')
                  , ' X', ' J'), 'DD', 'D'), 'FF', 'F'), 'KK', 'K')
                  , 'MM', 'M'), 'NN', 'N'), 'PP', 'P'), 'SS', 'S')
                  , 'TT', 'T') AS clave
            ) AS sonido
            WHERE (:id_cliente IS NULL OR IdCliente = :id_cliente)
              AND (:identificacion IS NULL OR Identificacion = :identificacion)
              AND (:email IS NULL OR Email = :email)
              AND (:agencia IS NULL OR IdAgenciaRegistro = :agencia)
              AND (:tipo_cliente IS NULL OR TipoCliente = :tipo_cliente)
              AND (:estado IS NULL OR Estado = :estado)
              -- PAR-I09: el número que tenía en una entidad absorbida.
              AND (:numero_anterior IS NULL
                   OR IdCliente IN (SELECT IdCliente FROM Sistema.AbsorcionNumero
                                    WHERE NumeroAnterior = :numero_anterior))
              -- Solo dígitos y por el final: el prefijo del país o el 0 no importan.
              AND (:telefono IS NULL
                   OR REPLACE(TRANSLATE(TelefonoCelular, '+-(). ', '      '), ' ', '')
                      LIKE :telefono
                   OR REPLACE(TRANSLATE(TelefonoConvencional, '+-(). ', '      '), ' ', '')
                      LIKE :telefono)
              -- Parecido: cada palabra buscada empieza alguna del nombre, en cualquier orden.
              AND (tal_cual = 1
                   OR (clave LIKE :sonido_1
                       AND (:sonido_2 IS NULL OR clave LIKE :sonido_2)
                       AND (:sonido_3 IS NULL OR clave LIKE :sonido_3)
                       AND (:sonido_4 IS NULL OR clave LIKE :sonido_4)
                       AND (:sonido_5 IS NULL OR clave LIKE :sonido_5)
                       AND (:sonido_6 IS NULL OR clave LIKE :sonido_6)))
        )
        SELECT p.*, t.total
        FROM (SELECT COUNT(*) AS total FROM Filtrados) AS t
        LEFT JOIN Filtrados AS p
          ON p.numero_fila > :offset AND p.numero_fila <= :limite
        ORDER BY p.numero_fila
        """,
        {
            "id_cliente": id_cliente,
            "nombre_inicio": None if nombre is None else patron_inicio(nombre),
            "nombre_palabra": None if nombre is None else "% " + patron_inicio(nombre),
            **{
                f"sonido_{i}": patron
                for i, patron in enumerate(patrones_sonido(nombre), start=1)
            },
            "telefono": None if telefono is None else "%" + numero_nacional(telefono),
            "identificacion": identificacion,
            "email": email,
            "agencia": id_agencia_registro,
            "tipo_cliente": tipo_cliente,
            "estado": estado,
            "numero_anterior": numero_anterior,
            "campo": campo,
            "direccion": direccion,
            "offset": (page - 1) * page_size,
            "limite": page * page_size,
        },
    )
    total = int(filas[0]["total"]) if filas else 0
    clientes = [fila for fila in filas if fila["id_cliente"] is not None]
    direcciones: dict[int, list[dict[str, Any]]] = {}
    for row in _direcciones_por_clientes(
        conn,
        [c["id_cliente"] for c in clientes],
        solo_activas=solo_direcciones_activas,
    ):
        direcciones.setdefault(row["id_cliente"], []).append(row)
    for cliente in clientes:
        cliente["direcciones"] = direcciones.get(cliente["id_cliente"], [])
    return clientes, total


def patron_inicio(texto: str) -> str:
    """LIKE "empieza con": el texto del usuario nunca actúa como comodín (ASVS 1.2.x)."""
    escapado = (
        texto.upper()
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
        .replace("[", "\\[")
    )
    return escapado + "%"


def obtener_cliente_detalle(conn: Connection, id_cliente: int) -> dict[str, Any] | None:
    filas, _ = consultar_clientes(
        conn, id_cliente=id_cliente, page_size=1, solo_direcciones_activas=True
    )
    return filas[0] if filas else None


def bloquear_cliente(conn: Connection, id_cliente: int) -> dict[str, Any] | None:
    """Bloqueo de actualización hasta commit/rollback, también con RCSI."""
    return _one(
        conn,
        """
        SELECT IdCliente AS id_cliente, Estado AS estado, TipoCliente AS tipo_cliente,
               TipoDocumento AS tipo_documento,
               FechaNacimiento AS fecha_nacimiento
        FROM Clientes.Cliente WITH (UPDLOCK, HOLDLOCK)
        WHERE IdCliente = :id_cliente
    """,
        {"id_cliente": id_cliente},
    )


def actualizar_cliente(
    conn: Connection, id_cliente: int, cambios: dict[str, Any]
) -> None:
    params: dict[str, Any] = {"id_cliente": id_cliente}
    for campo in CAMPOS_EDICION_CLIENTE:
        params[campo] = cambios.get(campo)
        params["enviado_" + campo] = campo in cambios
    conn.execute(
        text("""
        UPDATE Clientes.Cliente
        SET Nombres = CASE WHEN :enviado_nombres = 1 THEN :nombres ELSE Nombres END,
            Apellidos = CASE WHEN :enviado_apellidos = 1 THEN :apellidos ELSE Apellidos END,
            RazonSocial = CASE WHEN :enviado_razon_social = 1 THEN :razon_social ELSE RazonSocial END,
            NombreComercial = CASE WHEN :enviado_nombre_comercial = 1 THEN :nombre_comercial ELSE NombreComercial END,
            IdActividadEconomica = CASE WHEN :enviado_id_actividad_economica = 1 THEN :id_actividad_economica ELSE IdActividadEconomica END,
            EstadoCivil = CASE WHEN :enviado_estado_civil = 1 THEN :estado_civil ELSE EstadoCivil END,
            TelefonoConvencional = CASE WHEN :enviado_telefono_convencional = 1 THEN :telefono_convencional ELSE TelefonoConvencional END,
            TelefonoCelular = CASE WHEN :enviado_telefono_celular = 1 THEN :telefono_celular ELSE TelefonoCelular END,
            Email = CASE WHEN :enviado_email = 1 THEN :email ELSE Email END
        WHERE IdCliente = :id_cliente
    """),
        params,
    )


CAMPOS_SENSIBLES_CLIENTE = {
    "nombres": "Nombres",
    "apellidos": "Apellidos",
    "razon_social": "RazonSocial",
    "fecha_nacimiento": "FechaNacimiento",
    "tipo_documento": "TipoDocumento",
    "identificacion": "Identificacion",
    "email": "Email",
}


def bloquear_datos_sensibles(
    conn: Connection, id_cliente: int
) -> dict[str, Any] | None:
    """E5-04: datos que decide la aprobación, bloqueados hasta commit/rollback."""
    return _one(
        conn,
        """
        SELECT IdCliente AS id_cliente, Estado AS estado, TipoCliente AS tipo_cliente,
               Identificacion AS identificacion, TipoDocumento AS tipo_documento,
               Nombres AS nombres, Apellidos AS apellidos, RazonSocial AS razon_social,
               FechaNacimiento AS fecha_nacimiento, Genero AS genero,
               EstadoCivil AS estado_civil, Email AS email
        FROM Clientes.Cliente WITH (UPDLOCK, HOLDLOCK)
        WHERE IdCliente = :id_cliente
    """,
        {"id_cliente": id_cliente},
    )


def otro_cliente_con_identificacion(
    conn: Connection, identificacion: str, id_cliente: int
) -> bool:
    """Incluye eliminados: el documento queda reservado (C-4)."""
    return (
        _one(
            conn,
            """
            SELECT TOP (1) 1 AS existe FROM Clientes.Cliente WITH (UPDLOCK, HOLDLOCK)
            WHERE Identificacion = :identificacion AND IdCliente <> :id_cliente
            """,
            {"identificacion": identificacion, "id_cliente": id_cliente},
        )
        is not None
    )


def actualizar_cliente_sensible(
    conn: Connection, id_cliente: int, cambios: dict[str, Any]
) -> None:
    """Aplica una solicitud aprobada; cambiar el correo borra su marca de verificado."""
    params: dict[str, Any] = {"id_cliente": id_cliente}
    for campo in CAMPOS_SENSIBLES_CLIENTE:
        params[campo] = cambios.get(campo)
        params["enviado_" + campo] = campo in cambios
    resultado = conn.execute(
        text("""
        UPDATE Clientes.Cliente
        SET Nombres = CASE WHEN :enviado_nombres = 1 THEN :nombres ELSE Nombres END,
            Apellidos = CASE WHEN :enviado_apellidos = 1 THEN :apellidos ELSE Apellidos END,
            RazonSocial = CASE WHEN :enviado_razon_social = 1 THEN :razon_social ELSE RazonSocial END,
            FechaNacimiento = CASE WHEN :enviado_fecha_nacimiento = 1 THEN :fecha_nacimiento ELSE FechaNacimiento END,
            TipoDocumento = CASE WHEN :enviado_tipo_documento = 1 THEN :tipo_documento ELSE TipoDocumento END,
            Identificacion = CASE WHEN :enviado_identificacion = 1 THEN :identificacion ELSE Identificacion END,
            Email = CASE WHEN :enviado_email = 1 THEN :email ELSE Email END,
            EmailVerificadoPor = CASE WHEN :enviado_email = 1 THEN NULL ELSE EmailVerificadoPor END,
            FechaEmailVerificado = CASE WHEN :enviado_email = 1 THEN NULL ELSE FechaEmailVerificado END
        WHERE IdCliente = :id_cliente
    """),
        params,
    )
    if resultado.rowcount != 1:
        raise RuntimeError("La actualización del cliente no afectó una sola fila.")


def archivo_respaldo_valido(
    conn: Connection, id_cliente: int, id_archivo: int
) -> bool | None:
    """Respaldo de E5-08 vigente y limpio del mismo cliente; None si E5-08 no está instalado.

    Punto único de integración con E5-08 (Clientes.ClienteArchivo): ajustar aquí
    nombres de columnas si esa historia los define distinto.
    """
    instalado = conn.execute(
        text(
            "SELECT CASE WHEN OBJECT_ID('Clientes.ClienteArchivo','U') IS NULL THEN 0 ELSE 1 END"
        )
    ).scalar_one()
    if not instalado:
        return None
    return (
        conn.execute(
            text("""
            SELECT TOP (1) 1 FROM Clientes.ClienteArchivo WITH (HOLDLOCK)
            WHERE IdArchivo = :id_archivo AND IdCliente = :id_cliente
              AND Reemplazado = 0 AND EstadoAnalisis = 'Limpio'
        """),
            {"id_archivo": id_archivo, "id_cliente": id_cliente},
        ).first()
        is not None
    )


def actualizar_estado_cliente(
    conn: Connection, id_cliente: int, estado: str, motivo: str | None = None
) -> None:
    conn.execute(
        text("""
        UPDATE Clientes.Cliente
        SET Estado = :estado, MotivoEstado = :motivo
        WHERE IdCliente = :id_cliente
    """),
        {"id_cliente": id_cliente, "estado": estado, "motivo": motivo},
    )


SQL_ANONIMIZAR_NATURAL = """
    UPDATE Clientes.Cliente
    SET Nombres = 'CLIENTE ELIMINADO',
        Apellidos = 'ELIMINADO',
        NombreComercial = NULL,
        Email = :email,
        TelefonoCelular = '0000000000',
        TelefonoConvencional = NULL,
        FechaNacimiento = '1900-01-01',
        EmailVerificadoPor = NULL,
        FechaEmailVerificado = NULL
    WHERE IdCliente = :id_cliente
"""

SQL_ANONIMIZAR_JURIDICO = """
    UPDATE Clientes.Cliente
    SET Nombres = 'CLIENTE ELIMINADO',
        RazonSocial = 'CLIENTE ELIMINADO',
        NombreComercial = NULL,
        Email = :email,
        TelefonoCelular = '0000000000',
        TelefonoConvencional = NULL,
        FechaNacimiento = '1900-01-01',
        EmailVerificadoPor = NULL,
        FechaEmailVerificado = NULL
    WHERE IdCliente = :id_cliente
"""

SQL_ANONIMIZAR_DIRECCIONES = """
    UPDATE Clientes.Direcciones
    SET CalleDireccion = 'ANONIMIZADO',
        ReferenciaUbicacion = 'ANONIMIZADO',
        Sector = NULL,
        CodigoPostal = NULL,
        Estado = 'Eliminado'
    WHERE IdCliente = :id_cliente
"""

SQL_ANONIMIZAR_EMAILS = """
    UPDATE Clientes.ClienteEmail
    SET Email = 'eliminado.' + CAST(:id_cliente AS varchar(20)) + '.' + CAST(IdClienteEmail AS varchar(20)) + '@anonimizado.invalid',
        Estado = 'I',
        VerificadoPor = NULL,
        FechaVerificacion = NULL
    WHERE IdCliente = :id_cliente
"""


def anonimizar_cliente(
    conn: Connection,
    id_cliente: int,
    tipo_cliente: str,
    *,
    modificado_por: int,
    direccion_ip: str,
    id_solicitud: int | None = None,
) -> None:
    """Anonimiza los datos personales del cliente tras la aprobación de su eliminación.

    Cumplimiento con la Ley Orgánica de Protección de Datos Personales (LOPDP):
    aplica el derecho de supresión manteniendo la debida conservación legal.
    El historial de auditoría (Clientes.ClientesHis, inmutable) y los productos
    financieros cerrados (cuentas, créditos) se conservan por obligación legal
    de conservación (artículos de conservación de la LOPDP y normativas de
    organismos de control de la entidad financiera).
    El documento de identificación (Identificacion) NO se modifica: queda
    reservado para garantizar la unicidad e integridad referencial (decisión C-4).
    Las fichas que se unieron a esta son de la misma persona y se anonimizan con ella.
    """
    sql_cliente = (
        SQL_ANONIMIZAR_NATURAL if tipo_cliente == "Natural" else SQL_ANONIMIZAR_JURIDICO
    )
    motivo = (
        f"Anonimización por eliminación (solicitud {id_solicitud})"
        if id_solicitud
        else "Anonimización por eliminación"
    )
    observaciones = observaciones_cambio(None, "Datos personales anonimizados", motivo)
    for ficha in (id_cliente, *fichas_unidas(conn, id_cliente)):
        conn.execute(
            text(sql_cliente),
            {"id_cliente": ficha, "email": f"eliminado.{ficha}@anonimizado.invalid"},
        )
        conn.execute(text(SQL_ANONIMIZAR_DIRECCIONES), {"id_cliente": ficha})
        conn.execute(text(SQL_ANONIMIZAR_EMAILS), {"id_cliente": ficha})
        insertar_historial_cliente(
            conn,
            id_cliente=ficha,
            tipo_operacion="D",
            campo="ANONIMIZACION",
            modificado_por=modificado_por,
            direccion_ip=direccion_ip,
            observaciones=observaciones,
            valor_anterior=None,
            valor_nuevo="Datos personales anonimizados",
            id_solicitud=id_solicitud,
        )


def reincorporar_cliente(
    conn: Connection,
    id_cliente: int,
    datos: ClienteCreate,
    *,
    id_agencia: str | None = None,
    id_solicitud: int,
) -> None:
    """Actualiza datos personales de un cliente eliminado a estado Pendiente.

    WHERE IdCliente = :id_cliente AND Estado = 'Eliminado'.
    No modifica Identificacion, TipoDocumento, TipoCliente, CreadoPor ni FechaRegistro.
    """
    motivo_estado = f"Reincorporación (solicitud {id_solicitud})"
    resultado = conn.execute(
        text("""
        UPDATE Clientes.Cliente
        SET Nombres = :nombres,
            Apellidos = :apellidos,
            RazonSocial = :razon_social,
            NombreComercial = :nombre_comercial,
            IdActividadEconomica = :id_actividad_economica,
            FechaNacimiento = :fecha_nacimiento,
            Genero = :genero,
            EstadoCivil = :estado_civil,
            CodigoPaisNacionalidad = :codigo_pais_nacionalidad,
            TelefonoConvencional = :telefono_convencional,
            TelefonoCelular = :telefono_celular,
            Email = :email,
            ConsentimientoDatos = 1,
            FechaConsentimiento = SYSUTCDATETIME(),
            EmailVerificadoPor = NULL,
            FechaEmailVerificado = NULL,
            Estado = 'Pendiente',
            MotivoEstado = :motivo_estado,
            IdAgenciaRegistro = CASE WHEN :id_agencia IS NOT NULL THEN :id_agencia ELSE IdAgenciaRegistro END
        WHERE IdCliente = :id_cliente AND Estado = 'Eliminado'
        """),
        {
            "id_cliente": id_cliente,
            "nombres": datos.nombres,
            "apellidos": datos.apellidos,
            "razon_social": datos.razon_social,
            "nombre_comercial": datos.nombre_comercial,
            "id_actividad_economica": datos.id_actividad_economica,
            "fecha_nacimiento": datos.fecha_nacimiento,
            "genero": datos.genero,
            "estado_civil": datos.estado_civil,
            "codigo_pais_nacionalidad": datos.codigo_pais_nacionalidad,
            "telefono_convencional": datos.telefono_convencional,
            "telefono_celular": datos.telefono_celular,
            "email": datos.email.lower(),
            "motivo_estado": motivo_estado,
            "id_agencia": id_agencia,
        },
    )
    if resultado.rowcount != 1:
        raise RuntimeError("La reincorporación no afectó una sola fila.")


def invalidar_riesgos_cliente(conn: Connection, id_cliente: int) -> None:
    """Marca no vigentes todas las evaluaciones de riesgo anteriores."""
    conn.execute(
        text("""
        UPDATE Clientes.RiesgoCliente
        SET EsVigente = 0
        WHERE IdCliente = :id_cliente
        """),
        {"id_cliente": id_cliente},
    )


def cuentas_para_cambio_estado(
    conn: Connection, id_cliente: int
) -> list[dict[str, Any]]:
    return _rows(
        conn,
        """
        SELECT Estado AS estado, Saldo AS saldo, SaldoRetenido AS saldo_retenido
        FROM Cuentas.Cuenta WITH (UPDLOCK, HOLDLOCK)
        WHERE IdCliente = :id_cliente
    """,
        {"id_cliente": id_cliente},
    )


def desembolsos_para_cambio_estado(
    conn: Connection, id_cliente: int
) -> list[dict[str, Any]]:
    # Se lee el rango completo: también bloquea nuevos desembolsos del cliente.
    return _rows(
        conn,
        """
        SELECT IdSolicitud AS id_solicitud, Estado AS estado
        FROM Credito.CreditoDesembolso WITH (UPDLOCK, HOLDLOCK)
        WHERE IdCliente = :id_cliente
    """,
        {"id_cliente": id_cliente},
    )


def resumen_para_cambio_estado(
    conn: Connection, id_solicitud: int
) -> list[dict[str, Any]]:
    return _rows(
        conn,
        """
        SELECT Version AS version, NumeroTotalCuotas AS numero_total_cuotas
        FROM Credito.CreditoResumen WITH (UPDLOCK, HOLDLOCK)
        WHERE IdSolicitud = :id_solicitud AND EsVigente = 1
    """,
        {"id_solicitud": id_solicitud},
    )


def cuotas_para_cambio_estado(
    conn: Connection, id_solicitud: int
) -> list[dict[str, Any]]:
    """Cuotas del plan vigente, pagos y mora; no usa Estado de la solicitud."""
    return _rows(
        conn,
        """
        SELECT p.IdPlanCuota AS id_plan_cuota, p.Version AS version,
               p.Numero AS numero, c.IdCuota AS id_cuota, c.Estado AS estado,
               c.CapitalOriginal - c.CapitalAbonado AS capital_pendiente,
               c.Interes AS interes, c.TotalSeguros AS seguros,
               c.TotalImpuestos AS impuestos,
               pg.capital_pagado, pg.interes_pagado, pg.seguros_pagados,
               pg.impuestos_pagados,
               COALESCE(m.mora_pendiente, 0) AS mora_pendiente
        FROM Credito.CreditoPlanAmortizacion AS p WITH (UPDLOCK, HOLDLOCK)
        LEFT JOIN Credito.CreditoCuota AS c WITH (UPDLOCK, HOLDLOCK)
          ON c.IdPlanCuota = p.IdPlanCuota AND c.IdSolicitud = p.IdSolicitud
        OUTER APPLY (
            SELECT SUM(Capital) AS capital_pagado, SUM(Interes) AS interes_pagado,
                   SUM(TotalSeguros) AS seguros_pagados, SUM(TotalImpuestos) AS impuestos_pagados
            FROM Credito.CreditoCuotaPago WITH (UPDLOCK, HOLDLOCK)
            WHERE IdCuota = c.IdCuota
        ) AS pg
        OUTER APPLY (
            SELECT SUM(RecargoMora) AS mora_pendiente
            FROM Credito.CreditoCuotaMora AS mora WITH (UPDLOCK, HOLDLOCK)
            JOIN Credito.CreditoCuota AS cuota_mora WITH (UPDLOCK, HOLDLOCK)
              ON cuota_mora.IdCuota = mora.IdCuota
            WHERE cuota_mora.IdSolicitud = p.IdSolicitud AND mora.Liquidada = 0
        ) AS m
        WHERE p.IdSolicitud = :id_solicitud AND p.EsVigente = 1
        ORDER BY p.Numero, p.IdPlanCuota
    """,
        {"id_solicitud": id_solicitud},
    )


def listar_historial_cliente(
    conn: Connection,
    id_cliente: int,
    *,
    page: int,
    page_size: int,
    campo: str,
    direccion: str,
) -> tuple[list[dict[str, Any]], int]:
    """SQL estático; el servicio lee valorAnterior del JSON versionado."""
    filas = _rows(
        conn,
        """
        WITH Historial AS (
            SELECT IdHistorial AS id_historial, TipoOperacion AS tipo_operacion,
                   CampoModificado AS campo_modificado,
                   ModificadoPor AS modificado_por, DireccionIP AS direccion_ip,
                   FechaModificacion AS fecha_modificacion, Observaciones AS observaciones,
                   ValorAnterior AS valor_anterior_columna, ValorNuevo AS valor_nuevo,
                   IdSolicitud AS id_solicitud,
                   ROW_NUMBER() OVER (ORDER BY
                       CASE WHEN :campo = 'IdHistorial' AND :direccion = 'asc'
                            THEN IdHistorial END ASC,
                       CASE WHEN :campo = 'IdHistorial' AND :direccion = 'desc'
                            THEN IdHistorial END DESC,
                       CASE WHEN :campo = 'FechaModificacion' AND :direccion = 'asc'
                            THEN FechaModificacion END ASC,
                       CASE WHEN :campo = 'FechaModificacion' AND :direccion = 'desc'
                            THEN FechaModificacion END DESC,
                       CASE WHEN :campo = 'TipoOperacion' AND :direccion = 'asc'
                            THEN TipoOperacion END ASC,
                       CASE WHEN :campo = 'TipoOperacion' AND :direccion = 'desc'
                            THEN TipoOperacion END DESC,
                       CASE WHEN :campo = 'CampoModificado' AND :direccion = 'asc'
                            THEN CampoModificado END ASC,
                       CASE WHEN :campo = 'CampoModificado' AND :direccion = 'desc'
                            THEN CampoModificado END DESC,
                       CASE WHEN :campo = 'ModificadoPor' AND :direccion = 'asc'
                            THEN ModificadoPor END ASC,
                       CASE WHEN :campo = 'ModificadoPor' AND :direccion = 'desc'
                            THEN ModificadoPor END DESC,
                       IdHistorial DESC
                   ) AS numero_fila
            FROM Clientes.ClientesHis
            WHERE IdCliente = :id_cliente
        )
        SELECT p.*, t.total
        FROM (SELECT COUNT(*) AS total FROM Historial) AS t
        LEFT JOIN Historial AS p
          ON p.numero_fila > :offset AND p.numero_fila <= :limite
        ORDER BY p.numero_fila
        """,
        {
            "id_cliente": id_cliente,
            "campo": campo,
            "direccion": direccion,
            "offset": (page - 1) * page_size,
            "limite": page * page_size,
        },
    )
    total = int(filas[0]["total"]) if filas else 0
    return [fila for fila in filas if fila["id_historial"] is not None], total


def listar_cuentas_perfil(
    conn: Connection, id_cliente: int, *, agencia: str | None = None
) -> list[dict[str, Any]]:
    return _rows(
        conn,
        """
        SELECT c.IdCuenta AS id_cuenta, c.NumeroCuenta AS numero_cuenta,
               c.IdCliente AS id_cliente, c.IdAgencia AS id_agencia,
               c.IdProducto AS id_producto,
               CASE WHEN tp.Codigo='CERTIFICADO_APORTACION' THEN tp.Codigo
                    ELSE p.TipoCuenta END AS tipo_cuenta,
               c.Saldo AS saldo, c.SaldoRetenido AS saldo_retenido,
               c.Saldo - c.SaldoRetenido AS saldo_disponible,
               p.PermiteOperacionesPresenciales AS presencial, tp.Codigo AS codigo_tipo,
               c.Estado AS estado, c.FechaApertura AS fecha_apertura,
               c.FechaUltimoMovimiento AS fecha_ultimo_movimiento,
               c.FechaCierre AS fecha_cierre
        FROM Cuentas.Cuenta AS c
        INNER JOIN ProductosFinancieros.Producto AS p
          ON p.IdProducto = c.IdProducto AND p.IdEntidad = c.IdEntidad
        LEFT JOIN ProductosFinancieros.TipoProducto AS tp ON tp.IdTipoProducto=p.IdTipoProducto
        WHERE c.IdCliente = :id_cliente AND c.IdEntidad = CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad'))
          AND (:agencia IS NULL OR c.IdAgencia = :agencia)
        ORDER BY c.IdCuenta
        """,
        {"id_cliente": id_cliente, "agencia": agencia},
    )


def listar_tarjetas_perfil(conn: Connection, id_cliente: int) -> list[dict[str, Any]]:
    return _rows(
        conn,
        """
        SELECT IdTarjeta AS id_tarjeta, TokenTarjeta AS token_tarjeta,
               RTRIM(NumeroEnmascarado) AS numero_enmascarado,
               TipoTarjeta AS tipo_tarjeta, NombreTarjeta AS nombre_tarjeta,
               IdCliente AS id_cliente, IdCuenta AS id_cuenta,
               IdProducto AS id_producto, Estado AS estado_actual,
               EsExtension AS es_extension, IdTarjetaTitular AS id_tarjeta_titular,
               PinAsignado AS pin_asignado, FechaEmision AS fecha_emision,
               FechaExpiracion AS fecha_expiracion
        FROM Tarjeta.Tarjeta
        WHERE IdCliente = :id_cliente
        ORDER BY IdTarjeta
        """,
        {"id_cliente": id_cliente},
    )


def listar_creditos_perfil(conn: Connection, id_cliente: int) -> list[dict[str, Any]]:
    """Conserva solicitudes que todavía no tienen un resumen de desembolso."""
    return _rows(
        conn,
        """
        SELECT s.IdSolicitud AS id_solicitud, s.NumeroSolicitud AS numero_solicitud,
               t.Nombre AS tipo_credito, r.MontoDesembolsado AS monto_desembolsado,
               r.SaldoCapital AS saldo_capital, r.ProximoVencimiento AS proxima_cuota,
               s.Estado AS estado
        FROM Credito.CreditoSolicitud AS s
        JOIN Credito.TipoCredito AS t ON t.IdTipoCredito = s.IdTipoCredito
        LEFT JOIN Credito.CreditoResumen AS r ON r.IdSolicitud = s.IdSolicitud
        WHERE s.IdCliente = :id_cliente
        ORDER BY s.IdSolicitud
        """,
        {"id_cliente": id_cliente},
    )


def _desmarcar_principal(conn: Connection, id_cliente: int) -> None:
    """Pone EsPrincipal = 0 en la dirección principal activa del cliente."""
    conn.execute(
        text("""
            UPDATE Clientes.Direcciones
            SET EsPrincipal = 0
            WHERE IdCliente = :id_cliente
              AND EsPrincipal = 1
              AND Estado = 'Activo'
        """),
        {"id_cliente": id_cliente},
    )


def insertar_direccion(
    conn: Connection,
    id_cliente: int,
    datos: dict[str, Any],
    *,
    modificado_por: int,
    direccion_ip: str,
) -> dict[str, Any]:
    """Inserta una dirección y registra historial (CLI-10).

    Si es_principal, desmarca la anterior primero.
    Retorna el dict de la dirección creada.
    """
    if datos.get("es_principal"):
        _desmarcar_principal(conn, id_cliente)

    ahora = datetime.now(UTC)
    sql = """
        SET NOCOUNT ON;
        DECLARE @TblDir TABLE (IdDireccion INT);

        INSERT INTO Clientes.Direcciones (
            IdCliente, TipoDireccion, IdCiudad, Sector,
            CalleDireccion, ReferenciaUbicacion, CodigoPostal, EsPrincipal,
            Estado, FechaRegistro, CreadoPor
        )
        OUTPUT INSERTED.IdDireccion INTO @TblDir
        VALUES (
            :id_cliente, :tipo_direccion, :id_ciudad, :sector,
            :calle_direccion, :referencia_ubicacion, :codigo_postal, :es_principal,
            :estado, :fecha_registro, :creado_por
        );

        SELECT IdDireccion          AS id_direccion,
               TipoDireccion        AS tipo_direccion,
               -- El país sale de la ciudad: Direcciones ya no tiene CodigoPais
               (SELECT c.CodigoPais FROM Catalogo.Ciudad AS c
                WHERE c.IdCiudad = Clientes.Direcciones.IdCiudad) AS codigo_pais,
               IdCiudad             AS id_ciudad,
               Sector               AS sector,
               CalleDireccion       AS calle_direccion,
               ReferenciaUbicacion  AS referencia_ubicacion,
               CodigoPostal         AS codigo_postal,
               EsPrincipal          AS es_principal,
               Estado               AS estado
        FROM Clientes.Direcciones
        WHERE IdDireccion = (SELECT TOP 1 IdDireccion FROM @TblDir);
    """
    params = {
        "id_cliente": id_cliente,
        "tipo_direccion": datos["tipo_direccion"],
        "codigo_pais": datos["codigo_pais"],
        "id_ciudad": datos["id_ciudad"],
        "sector": datos.get("sector"),
        "calle_direccion": datos["calle_direccion"],
        "referencia_ubicacion": datos["referencia_ubicacion"],
        "codigo_postal": datos.get("codigo_postal"),
        "es_principal": datos.get("es_principal", False),
        "estado": "Activo",
        "fecha_registro": ahora,
        # CreadoPor es NOT NULL: quien registra la dirección
        "creado_por": modificado_por,
    }
    row = _one(conn, sql, params)
    if not row:
        raise RuntimeError("No se pudo obtener la dirección insertada.")

    _insertar_historial(
        conn,
        id_cliente=id_cliente,
        tipo_operacion="I",
        campo="DIRECCION",
        valor_anterior=None,
        modificado_por=modificado_por,
        direccion_ip=direccion_ip,
        observaciones=f"Dirección {row['id_direccion']} creada",
    )

    return row


def obtener_direccion(
    conn: Connection, id_cliente: int, id_direccion: int
) -> dict[str, Any] | None:
    """Retorna la dirección si pertenece al cliente, o None."""
    return _one(
        conn,
        """
        SELECT IdDireccion          AS id_direccion,
               TipoDireccion        AS tipo_direccion,
               -- El país sale de la ciudad: Direcciones ya no tiene CodigoPais
               (SELECT c.CodigoPais FROM Catalogo.Ciudad AS c
                WHERE c.IdCiudad = Clientes.Direcciones.IdCiudad) AS codigo_pais,
               IdCiudad             AS id_ciudad,
               Sector               AS sector,
               CalleDireccion       AS calle_direccion,
               ReferenciaUbicacion  AS referencia_ubicacion,
               CodigoPostal         AS codigo_postal,
               EsPrincipal          AS es_principal,
               Estado               AS estado
        FROM Clientes.Direcciones
        WHERE IdDireccion = :id_direccion
          AND IdCliente = :id_cliente
        """,
        {"id_direccion": id_direccion, "id_cliente": id_cliente},
    )


def actualizar_direccion(
    conn: Connection,
    id_cliente: int,
    id_direccion: int,
    cambios: dict[str, Any],
    *,
    modificado_por: int,
    direccion_ip: str,
    valores_anteriores: dict[str, Any],
) -> dict[str, Any]:
    """Actualiza campos de una dirección y registra historial (CLI-11).

    Si es_principal pasa a True, desmarca la anterior.
    Retorna el dict actualizado.
    """
    if cambios.get("es_principal"):
        _desmarcar_principal(conn, id_cliente)

    params: dict[str, Any] = {"id_direccion": id_direccion, "id_cliente": id_cliente}
    for campo in (
        "tipo_direccion",
        "id_ciudad",
        "sector",
        "calle_direccion",
        "referencia_ubicacion",
        "codigo_postal",
        "es_principal",
    ):
        params[campo] = cambios.get(campo)
        params["enviado_" + campo] = campo in cambios
    # Para los campos omitidos se conserva la columna actual, nunca el snapshot anterior.
    sql = """
        SET NOCOUNT ON;
        UPDATE Clientes.Direcciones
        SET TipoDireccion = CASE WHEN :enviado_tipo_direccion = 1 THEN :tipo_direccion ELSE TipoDireccion END,
            IdCiudad = CASE WHEN :enviado_id_ciudad = 1 THEN :id_ciudad ELSE IdCiudad END,
            Sector = CASE WHEN :enviado_sector = 1 THEN :sector ELSE Sector END,
            CalleDireccion = CASE WHEN :enviado_calle_direccion = 1 THEN :calle_direccion ELSE CalleDireccion END,
            ReferenciaUbicacion = CASE WHEN :enviado_referencia_ubicacion = 1 THEN :referencia_ubicacion ELSE ReferenciaUbicacion END,
            CodigoPostal = CASE WHEN :enviado_codigo_postal = 1 THEN :codigo_postal ELSE CodigoPostal END,
            EsPrincipal = CASE WHEN :enviado_es_principal = 1 THEN :es_principal ELSE EsPrincipal END
        WHERE IdDireccion = :id_direccion AND IdCliente = :id_cliente;

        SELECT IdDireccion          AS id_direccion,
               TipoDireccion        AS tipo_direccion,
               -- El país sale de la ciudad: Direcciones ya no tiene CodigoPais
               (SELECT c.CodigoPais FROM Catalogo.Ciudad AS c
                WHERE c.IdCiudad = Clientes.Direcciones.IdCiudad) AS codigo_pais,
               IdCiudad             AS id_ciudad,
               Sector               AS sector,
               CalleDireccion       AS calle_direccion,
               ReferenciaUbicacion  AS referencia_ubicacion,
               CodigoPostal         AS codigo_postal,
               EsPrincipal          AS es_principal,
               Estado               AS estado
        FROM Clientes.Direcciones
        WHERE IdDireccion = :id_direccion AND IdCliente = :id_cliente;
    """
    row = _one(conn, sql, params)
    if not row:
        raise RuntimeError("Dirección no encontrada tras actualizar.")

    # Registrar cada cambio en historial
    for campo in cambios:
        _insertar_historial(
            conn,
            id_cliente=id_cliente,
            tipo_operacion="U",
            campo=f"DIRECCION.{campo}",
            valor_anterior=str(valores_anteriores.get(campo)),
            modificado_por=modificado_por,
            direccion_ip=direccion_ip,
            observaciones=f"Dirección {id_direccion} actualizada: {campo}",
        )

    return row


def eliminar_direccion_logica(
    conn: Connection,
    id_cliente: int,
    id_direccion: int,
    *,
    modificado_por: int,
    direccion_ip: str,
    estado_anterior: str,
) -> None:
    """El llamador bloquea el cliente; baja e historial comparten su transacción."""
    observaciones = observaciones_cambio(
        estado_anterior, "Eliminado", f"Baja lógica de dirección {id_direccion}"
    )
    conn.execute(
        text("""
            UPDATE Clientes.Direcciones
            SET Estado = 'Eliminado'
            WHERE IdDireccion = :id_direccion
              AND IdCliente = :id_cliente
        """),
        {"id_direccion": id_direccion, "id_cliente": id_cliente},
    )
    insertar_historial_cliente(
        conn,
        id_cliente=id_cliente,
        tipo_operacion="D",
        campo="DIRECCION.estado",
        modificado_por=modificado_por,
        direccion_ip=direccion_ip,
        observaciones=observaciones,
    )


def tipo_antecedente_activo(
    conn: Connection, id_tipo_antecedente: int
) -> dict[str, Any] | None:
    sql = """
        SELECT PuedeImpedirVinculacion AS impide_vinculacion
        FROM Catalogo.TipoAntecedente WITH (HOLDLOCK)
        WHERE IdTipoAntecedente = :id_tipo_antecedente AND Estado = 'Activo'
    """
    params: dict[str, Any] = {"id_tipo_antecedente": id_tipo_antecedente}
    if vigencias.instalada(conn, "Catalogo.TipoAntecedente"):
        sql += """ AND (VigenciaDesde IS NULL OR VigenciaDesde<=:fecha)
                   AND (VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)"""
        params["fecha"] = hoy()
    return _one(conn, sql, params)


def tipos_antecedente_activos(
    conn: Connection, ids: Sequence[int]
) -> list[dict[str, Any]]:
    """E5-06 · Catálogo de los antecedentes marcados (solo los activos)."""
    if not ids:
        return []
    sql = """
        SELECT IdTipoAntecedente AS id_tipo_antecedente, Categoria AS categoria,
               PuedeImpedirVinculacion AS impide_vinculacion, Nombre AS nombre
        FROM Catalogo.TipoAntecedente WITH (HOLDLOCK)
        WHERE Estado = 'Activo' AND IdTipoAntecedente IN :ids
    """
    params: dict[str, Any] = {"ids": list(ids)}
    if vigencias.instalada(conn, "Catalogo.TipoAntecedente"):
        sql += """ AND (VigenciaDesde IS NULL OR VigenciaDesde<=:fecha)
                   AND (VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)"""
        params["fecha"] = hoy()
    consulta = text(sql).bindparams(bindparam("ids", expanding=True))
    return [dict(f) for f in conn.execute(consulta, params).mappings()]


def nombres_antecedentes(conn: Connection, ids: Sequence[int]) -> dict[int, str]:
    """Nombre de cada tipo de antecedente, activo o no: una evaluación antigua puede
    citar un tipo que el catálogo ya dio de baja."""
    if not ids:
        return {}
    consulta = text(
        "SELECT IdTipoAntecedente AS id, Nombre AS nombre "
        "FROM Catalogo.TipoAntecedente WHERE IdTipoAntecedente IN :ids"
    ).bindparams(bindparam("ids", expanding=True))
    return {
        int(f["id"]): f["nombre"]
        for f in conn.execute(consulta, {"ids": list(ids)}).mappings()
    }


def datos_baja_cliente(conn: Connection, id_cliente: int) -> dict[str, Any]:
    """Motivo y fecha de la última baja (estado Eliminado), de la tabla de historial."""
    fila = _one(
        conn,
        """
        SELECT c.MotivoEstado AS motivo,
               (SELECT MAX(h.FechaModificacion) FROM Clientes.ClientesHis AS h
                WHERE h.IdCliente = c.IdCliente AND h.CampoModificado = 'Estado'
                  AND h.ValorNuevo = 'Eliminado') AS fecha_baja
        FROM Clientes.Cliente AS c
        WHERE c.IdCliente = :id_cliente
        """,
        {"id_cliente": id_cliente},
    )
    return fila or {"motivo": None, "fecha_baja": None}


def estado_evaluacion_riesgo(conn: Connection, id_cliente: int) -> dict[str, Any]:
    """E5-06 · Si el cliente ya consumió su evaluación y qué apertura sigue sin usar."""
    fila = _one(
        conn,
        """
        SELECT CASE WHEN EXISTS (
                   SELECT 1 FROM Clientes.RiesgoEvaluacionIntento WITH (UPDLOCK, HOLDLOCK)
                   WHERE IdCliente = :id_cliente) THEN 1 ELSE 0 END AS evaluado,
               (SELECT TOP (1) a.IdApertura
                FROM Clientes.RiesgoReevaluacion AS a WITH (UPDLOCK, HOLDLOCK)
                WHERE a.IdCliente = :id_cliente
                  AND NOT EXISTS (SELECT 1 FROM Clientes.RiesgoEvaluacionIntento AS i
                                  WHERE i.IdApertura = a.IdApertura)
                ORDER BY a.IdApertura) AS id_apertura
        """,
        {"id_cliente": id_cliente},
    )
    return {
        "evaluado": bool(fila and fila["evaluado"]),
        "id_apertura": fila["id_apertura"] if fila else None,
    }


def registrar_intento_riesgo(
    conn: Connection, id_cliente: int, id_apertura: int | None, evaluador: int
) -> int:
    """Consume la primera evaluación o la apertura; los índices únicos lo garantizan."""
    fila = _one(
        conn,
        """
        SET NOCOUNT ON;
        DECLARE @Intento TABLE (IdIntento INT);
        INSERT INTO Clientes.RiesgoEvaluacionIntento (IdCliente, IdApertura, Evaluador)
        OUTPUT INSERTED.IdIntento INTO @Intento
        VALUES (:id_cliente, :id_apertura, :evaluador);
        SELECT IdIntento AS id_intento FROM @Intento;
        """,
        {"id_cliente": id_cliente, "id_apertura": id_apertura, "evaluador": evaluador},
    )
    if fila is None:
        raise RuntimeError("No se pudo registrar el intento de evaluación.")
    return int(fila["id_intento"])


def vincular_intento_riesgo(
    conn: Connection,
    id_intento: int,
    *,
    id_evaluacion: int | None = None,
    id_solicitud: int | None = None,
) -> None:
    conn.execute(
        text(
            """
            UPDATE Clientes.RiesgoEvaluacionIntento
            SET IdEvaluacion = COALESCE(:id_evaluacion, IdEvaluacion),
                IdSolicitud = COALESCE(:id_solicitud, IdSolicitud)
            WHERE IdIntento = :id_intento
            """
        ),
        {
            "id_intento": id_intento,
            "id_evaluacion": id_evaluacion,
            "id_solicitud": id_solicitud,
        },
    )


def liberar_intento_riesgo(conn: Connection, id_intento: int) -> None:
    """Solo si la cola no aceptó la solicitud PEP: el intento no llegó a evaluarse."""
    conn.execute(
        text(
            "DELETE FROM Clientes.RiesgoEvaluacionIntento WHERE IdIntento = :id_intento "
            "AND IdEvaluacion IS NULL AND IdSolicitud IS NULL"
        ),
        {"id_intento": id_intento},
    )


def registrar_reevaluacion_riesgo(
    conn: Connection,
    id_cliente: int,
    *,
    motivo: str,
    solicitado_por: int,
    id_solicitud: int,
) -> None:
    conn.execute(
        text(
            """
            INSERT INTO Clientes.RiesgoReevaluacion
                (IdCliente, Motivo, SolicitadoPor, IdSolicitud)
            VALUES (:id_cliente, :motivo, :solicitado_por, :id_solicitud)
            """
        ),
        {
            "id_cliente": id_cliente,
            "motivo": motivo,
            "solicitado_por": solicitado_por,
            "id_solicitud": id_solicitud,
        },
    )


def listar_evaluaciones_riesgo(
    conn: Connection,
    id_cliente: int,
    *,
    id_evaluacion: int | None = None,
    solo_vigente: bool = False,
) -> list[dict[str, Any]]:
    """Lee los valores finales después del trigger; también permite leer el alta."""
    filas = _rows(
        conn,
        """
        SELECT r.IdEvaluacion AS id_evaluacion,
               r.IdCliente AS id_cliente,
               r.NivelRiesgoLAFT AS nivel_riesgo_laft,
               r.EsPEP AS es_pep,
               r.ResultadoEvaluacion AS resultado_evaluacion,
               r.FechaEvaluacion AS fecha_evaluacion,
               r.Evaluador AS evaluador,
               r.TieneAntecedentes AS tiene_antecedentes,
               r.IdTipoAntecedente AS id_tipo_antecedente,
               r.Observaciones AS observaciones,
               r.EsVigente AS es_vigente,
               r.VigenteHasta AS vigente_hasta,
               r.IdSolicitud AS id_solicitud,
               c.Estado AS estado_cliente,
               (SELECT STRING_AGG(CAST(a.IdTipoAntecedente AS varchar(10)), ',')
                FROM Clientes.RiesgoClienteAntecedente AS a
                WHERE a.IdEvaluacion = r.IdEvaluacion) AS antecedentes_csv
        FROM Clientes.RiesgoCliente AS r
        JOIN Clientes.Cliente AS c ON c.IdCliente = r.IdCliente
        WHERE r.IdCliente = :id_cliente
          AND (:id_evaluacion IS NULL OR r.IdEvaluacion = :id_evaluacion)
          AND (:solo_vigente = 0 OR r.EsVigente = 1)
        ORDER BY r.FechaEvaluacion DESC, r.IdEvaluacion DESC
        """,
        {
            "id_cliente": id_cliente,
            "id_evaluacion": id_evaluacion,
            "solo_vigente": solo_vigente,
        },
    )
    for fila in filas:
        texto = fila.pop("antecedentes_csv", None)
        fila["antecedentes"] = sorted(int(x) for x in texto.split(",")) if texto else []
    return filas


def insertar_evaluacion_riesgo(
    conn: Connection,
    id_cliente: int,
    datos: dict[str, Any],
    *,
    evaluador: int,
    direccion_ip: str,
    fecha_evaluacion: datetime,
    fecha_operativa: date,
    meses_vigencia: int,
    id_solicitud: int | None = None,
    antecedentes: Sequence[int] = (),
) -> dict[str, Any]:
    """Inserta con EsVigente=0; el trigger mantiene vigencia y estado del cliente.
    `antecedentes`: todos los marcados (E5-06); IdTipoAntecedente guarda el más grave.

    OUTPUT INTO captura solo la identidad; la lectura posterior refleja los
    cambios del trigger, que OUTPUT INSERTED no devuelve directamente.
    """
    params = {
        **{k: v for k, v in datos.items() if k != "antecedentes"},
        "id_cliente": id_cliente,
        "evaluador": evaluador,
        "fecha_evaluacion": fecha_evaluacion,
        "fecha_operativa": fecha_operativa,
        "meses_vigencia": meses_vigencia,
        "id_solicitud": id_solicitud,
    }
    row = _one(
        conn,
        """
        SET NOCOUNT ON;
        DECLARE @Evaluacion TABLE (IdEvaluacion INT);
        INSERT INTO Clientes.RiesgoCliente (
            IdCliente, NivelRiesgoLAFT, EsPEP, ResultadoEvaluacion,
            FechaEvaluacion, Evaluador, TieneAntecedentes, IdTipoAntecedente,
            Observaciones, EsVigente, VigenteHasta, IdSolicitud
        )
        OUTPUT INSERTED.IdEvaluacion INTO @Evaluacion
        VALUES (
            :id_cliente, :nivel_riesgo_laft, :es_pep, :resultado_evaluacion,
            :fecha_evaluacion, :evaluador, :tiene_antecedentes, :id_tipo_antecedente,
            :observaciones, 0, DATEADD(month, :meses_vigencia, CAST(:fecha_operativa AS date)),
            :id_solicitud
        );
        SELECT IdEvaluacion AS id_evaluacion FROM @Evaluacion;
        """,
        params,
    )
    if row is None:
        raise RuntimeError("No se pudo obtener la evaluación insertada.")
    for id_tipo in sorted(set(antecedentes)):
        conn.execute(
            text(
                "INSERT INTO Clientes.RiesgoClienteAntecedente "
                "(IdEvaluacion, IdTipoAntecedente) VALUES (:id_evaluacion, :id_tipo)"
            ),
            {"id_evaluacion": row["id_evaluacion"], "id_tipo": id_tipo},
        )

    filas = listar_evaluaciones_riesgo(
        conn, id_cliente, id_evaluacion=row["id_evaluacion"]
    )
    if not filas:
        raise RuntimeError("No se pudo leer la evaluación después del trigger.")

    _insertar_historial(
        conn,
        id_cliente=id_cliente,
        tipo_operacion="I",
        campo="RIESGO",
        valor_anterior=None,
        modificado_por=evaluador,
        direccion_ip=direccion_ip,
        observaciones=f"Evaluación de riesgo {row['id_evaluacion']} registrada",
    )
    return filas[0]
