"""Acceso a Organizacion.Agencia y lecturas de dependencias (solo SELECT en otros esquemas).

SQL parametrizado; los nombres de columna salen de constantes de este archivo, nunca de
la petición.
"""

import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy import (
    Connection,
    column,
    func,
    insert,
    select,
    table,
    text,
    update,
)

from app.core.api.errors import problema
from app.core.database.entidad import ENTIDAD_SQL, declarar_recurso
from app.core.database.entidad import id_actual as id_entidad_actual
from app.modules.catalogos import vigencia_ubicaciones, vigencias


class CorteOcupado(HTTPException):
    """Solo el timeout inmediato de sp_getapplock."""


def bloquear_corte_asignaciones(conn: Connection) -> None:
    """Serializa las asignaciones y bajas durante el corte, sin esperar con otros locks."""
    resultado = conn.scalar(
        text(f"""
        {declarar_recurso("'E104_CORTE_ASIGNACIONES'")}
        DECLARE @r int;
        EXEC @r=sys.sp_getapplock @Resource=@recurso,
             @LockMode='Exclusive', @LockOwner='Transaction', @LockTimeout=0;
        SELECT @r;
    """)
    )
    if resultado is None or resultado < 0:
        error = problema(
            409, "ASIGNACIONES_CAJA_OCUPADAS", "Hay un cambio concurrente de agencias."
        )
        if resultado == -1:
            raise CorteOcupado(error.status_code, error.detail)
        raise error


_COLUMNAS_ENTIDAD = {
    "id_entidad": "IdEntidad",
    "ruc": "RUC",
    "razon_social": "RazonSocial",
    "nombre_comercial": "NombreComercial",
    "tipo_organizacion": "TipoOrganizacion",
    "segmento": "Segmento",
    "numero_resolucion_seps": "NumeroResolucionSEPS",
    "fecha_constitucion": "FechaConstitucion",
    "representante_legal": "RepresentanteLegal",
    "identificacion_representante": "IdentificacionRepresentante",
    "telefono": "Telefono",
    "email": "Email",
    "sitio_web": "SitioWeb",
    "estado": "Estado",
    "fecha_registro": "FechaRegistro",
    "modificado_por": "ModificadoPor",
    "codigo_interno": "CodigoInterno",
    "direccion": "Direccion",
    "codigos_control": "CodigosControl",
    "datos_adicionales": "DatosAdicionales",
    "tipo_cooperativa": "TipoCooperativa",
    "referencia_autorizacion_terceros": "ReferenciaAutorizacionTerceros",
}
_TABLA_ENTIDAD = table(
    "Entidad",
    *(column(nombre) for nombre in _COLUMNAS_ENTIDAD.values()),
    schema="Organizacion",
)
_CAMPOS_EDITABLES_ENTIDAD = _COLUMNAS_ENTIDAD.keys() - {
    "id_entidad",
    "fecha_registro",
    "modificado_por",
}

Fila = dict[str, Any]


def _valor_entidad(valor: Any) -> Any:
    if isinstance(valor, dict):
        return json.dumps(valor, ensure_ascii=False)
    return valor


# Campo de la API -> columna. Solo estos se pueden actualizar con el PATCH.
COLUMNAS_EDITABLES = {
    "codigo": "Codigo",
    "tipo_agencia": "TipoAgencia",
    "estado": "Estado",
    "id_ciudad": "IdCiudad",
    "telefono": "Telefono",
    "direccion": "Direccion",
    "codigo_seps": "CodigoSeps",
    "responsable": "Responsable",
    "resolucion_apertura": "ResolucionApertura",
    "fecha_informe_asamblea_apertura": "FechaInformeAsambleaApertura",
    "permiso_funcionamiento": "PermisoFuncionamiento",
    "fecha_informe_asamblea_cierre": "FechaInformeAsambleaCierre",
}
COLUMNAS_CIERRE = {
    "fecha_cierre": "FechaCierre",
    "resolucion_cierre": "ResolucionCierre",
    "fecha_aviso_cierre": "FechaAvisoCierre",
    "cierre_dispuesto_por_control": "CierreDispuestoPorControl",
    "fecha_informe_asamblea_cierre": "FechaInformeAsambleaCierre",
}
_TABLA_AGENCIA = table(
    "Agencia",
    column("IdAgencia"),
    column("Estado"),
    *(
        column(nombre)
        for nombre in dict.fromkeys(
            (*COLUMNAS_EDITABLES.values(), *COLUMNAS_CIERRE.values())
        )
        if nombre != "Estado"
    ),
    schema="Organizacion",
)
_CUENTA = table(
    "Cuenta",
    column("IdCuenta"),
    column("NumeroCuenta"),
    column("IdAgencia"),
    column("Estado"),
    schema="Cuentas",
)
_CREDITO = table("Credito", column("IdAgencia"), column("Estado"), schema="Credito")
_APROBACION_TARJETA = table(
    "SolicitudAprobacionPendiente",
    column("IdAgencia"),
    column("Conciliada"),
    schema="Tarjeta",
)
_SOLICITUD = table(
    "CreditoSolicitud", column("IdAgencia"), column("Estado"), schema="Credito"
)
_ORDEN = table(
    "OrdenInterbancaria", column("IdAgencia"), column("Estado"), schema="Transacciones"
)
_RECIBIDA = table(
    "TransferenciaRecibida",
    column("IdAgencia"),
    column("Estado"),
    schema="Transacciones",
)
_ASIENTO = table(
    "AsientoContable", column("IdAgencia"), column("Estado"), schema="Contabilidad"
)


def _fila(conn: Connection, sql: str, parametros: dict[str, Any]) -> Fila | None:
    fila = conn.execute(text(sql), parametros).mappings().first()
    return dict(fila) if fila is not None else None


_PROYECCION_AGENCIA = """
    SELECT IdAgencia, Codigo, TipoAgencia, Estado, IdCiudad, Telefono, Direccion,
           FechaCreacion, CodigoSeps, Responsable, ResolucionApertura,
           FechaInformeAsambleaApertura, PermisoFuncionamiento, FechaCierre,
           ResolucionCierre, FechaAvisoCierre, CierreDispuestoPorControl,
           FechaInformeAsambleaCierre
    FROM Organizacion.Agencia
"""
_SELECT_AGENCIA = _PROYECCION_AGENCIA + " {pista} WHERE IdAgencia = :id"


def listar_agencias(conn: Connection, estado: str | None) -> list[Fila]:
    resultado = conn.execute(
        text(
            _PROYECCION_AGENCIA
            + """
            WHERE (:estado IS NULL OR Estado = :estado)
            ORDER BY CASE WHEN TipoAgencia = 'Matriz' THEN 0 ELSE 1 END, Codigo
        """
        ),
        {"estado": estado},
    )
    return [dict(fila) for fila in resultado.mappings()]


def bovedas_para_activar(conn: Connection, id_agencia: str) -> tuple[bool, bool]:
    fila = (
        conn.execute(
            text("""
            SELECT COUNT_BIG(*) AS mayores, COUNT_BIG(pulmon.IdBoveda) AS vinculadas
            FROM Boveda.Boveda AS mayor WITH (HOLDLOCK)
            LEFT JOIN Boveda.Boveda AS pulmon WITH (HOLDLOCK)
                ON pulmon.IdBovedaSuperior = mayor.IdBoveda
                AND pulmon.IdAgencia = mayor.IdAgencia
                AND pulmon.TipoBoveda = 'Menor' AND pulmon.Estado = 'A'
            WHERE mayor.IdAgencia = :agencia AND mayor.TipoBoveda = 'Mayor'
                AND mayor.Estado = 'A'
        """),
            {"agencia": id_agencia},
        )
        .mappings()
        .one()
    )
    return bool(fila["mayores"]), bool(fila["vinculadas"])


_LEER_AGENCIA = text(_SELECT_AGENCIA.replace("{pista}", ""))
# Bloqueo exclusivo hasta el commit: dos PATCH de la misma agencia se serializan
_LEER_AGENCIA_BLOQUEADA = text(
    _SELECT_AGENCIA.replace("{pista}", "WITH (UPDLOCK, HOLDLOCK)")
)


def obtener_agencia(
    conn: Connection, id_agencia: str, *, bloquear: bool = False
) -> Fila | None:
    sentencia = _LEER_AGENCIA_BLOQUEADA if bloquear else _LEER_AGENCIA
    fila = conn.execute(sentencia, {"id": id_agencia}).mappings().first()
    return dict(fila) if fila is not None else None


def version_agencia(conn: Connection, id_agencia: str) -> str | None:
    return conn.execute(
        text("""
            SELECT CONVERT(varchar(16), CAST(VersionFila AS binary(8)), 2)
            FROM Organizacion.Agencia WITH (UPDLOCK, HOLDLOCK)
            WHERE IdAgencia = :id
        """),
        {"id": id_agencia},
    ).scalar_one_or_none()


def existe_ciudad(conn: Connection, id_ciudad: int) -> bool:
    """Valida la ciudad que se va a asignar a una oficina."""
    if vigencias.instalada(conn, "Catalogo.Ciudad"):
        return vigencia_ubicaciones.ciudad_seleccionable(conn, id_ciudad)
    return (
        conn.execute(
            text("SELECT 1 FROM Catalogo.Ciudad WHERE IdCiudad = :id"),
            {"id": id_ciudad},
        ).first()
        is not None
    )


def conflictos_de_unicidad(
    conn: Connection,
    *,
    id_agencia: str | None,
    codigo: str | None,
    matriz: bool,
) -> set[str]:
    """Qué restricciones únicas violaría la fila (sin contar la propia agencia).

    UPDLOCK + HOLDLOCK: otra creación con el mismo código o una segunda Matriz
    espera a este commit. Los índices únicos siguen siendo la garantía final.
    """
    fila = _fila(
        conn,
        """
        SELECT
            CAST(CASE WHEN :codigo IS NOT NULL AND EXISTS (
                SELECT 1 FROM Organizacion.Agencia WITH (UPDLOCK, HOLDLOCK)
                WHERE Codigo = :codigo AND (:id IS NULL OR IdAgencia <> :id)) THEN 1 ELSE 0 END AS bit)
                AS Codigo,
            CAST(CASE WHEN :matriz = 1 AND EXISTS (
                SELECT 1 FROM Organizacion.Agencia WITH (UPDLOCK, HOLDLOCK)
                WHERE TipoAgencia = 'Matriz' AND (:id IS NULL OR IdAgencia <> :id)) THEN 1 ELSE 0 END
                AS bit) AS Matriz
        """,
        {"id": id_agencia, "codigo": codigo, "matriz": int(matriz)},
    )
    return {nombre for nombre, valor in (fila or {}).items() if valor}


def insertar_agencia(conn: Connection, datos: dict[str, Any]) -> str:
    """Genera un ID secuencial y crea la agencia en la transacción actual."""

    # La entidad 1 sigue con su secuencia; las demás, MAX + 1 con bloqueo de rango
    # hasta el commit (las agencias no se borran). El código tiene tres dígitos.
    # Sin SET NOCOUNT: en un lote sin parámetros quedaría activo en la conexión del pool
    numero = conn.execute(
        text(f"""
        DECLARE @entidad smallint = {ENTIDAD_SQL}, @numero int;
        IF @entidad = 1
            SET @numero = NEXT VALUE FOR Organizacion.SeqAgenciaId;
        ELSE
            SET @numero = (
                SELECT COALESCE(MAX(TRY_CONVERT(int, IdAgencia)), 0) + 1
                FROM Organizacion.Agencia WITH (UPDLOCK, HOLDLOCK)
                WHERE IdEntidad = @entidad
            );
        IF @numero > 999
            THROW 57980, 'No hay identificadores numericos disponibles.', 1;
        SELECT @numero;
        """)  # nosec B608 - solo constantes del codigo
    ).scalar_one()

    id_agencia = f"{int(numero):03d}"
    valores = {
        columna: datos[campo]
        for campo, columna in COLUMNAS_EDITABLES.items()
        if campo != "estado" and datos.get(campo) is not None
    }
    conn.execute(
        insert(_TABLA_AGENCIA).values(IdAgencia=id_agencia, Estado="I", **valores)
    )
    return id_agencia


def actualizar_agencia(
    conn: Connection, id_agencia: str, cambios: dict[str, Any]
) -> int:
    """Solo se escriben las columnas de los campos presentes en `cambios`."""
    desconocidos = set(cambios) - set(COLUMNAS_EDITABLES)
    if desconocidos:
        raise ValueError(f"Campos no editables: {sorted(desconocidos)}")
    valores = {COLUMNAS_EDITABLES[campo]: valor for campo, valor in cambios.items()}
    sentencia = update(_TABLA_AGENCIA).where(_TABLA_AGENCIA.c.IdAgencia == id_agencia)
    return int(conn.execute(sentencia.values(valores)).rowcount)


def cerrar_agencia(
    conn: Connection, id_agencia: str, anterior: str, datos: dict[str, Any]
) -> bool:
    valores = {columna: datos[campo] for campo, columna in COLUMNAS_CIERRE.items()}
    sentencia = update(_TABLA_AGENCIA).where(
        _TABLA_AGENCIA.c.IdAgencia == id_agencia,
        _TABLA_AGENCIA.c.Estado == anterior,
    )
    return conn.execute(sentencia.values(Estado="C", **valores)).rowcount == 1


def registrar_aviso_suspension(
    conn: Connection, id_agencia: str, datos: dict[str, Any]
) -> None:
    """La constancia queda en las mismas columnas del aviso de cierre."""
    campos = ("fecha_aviso_cierre", "cierre_dispuesto_por_control")
    conn.execute(
        update(_TABLA_AGENCIA)
        .where(_TABLA_AGENCIA.c.IdAgencia == id_agencia)
        .values({COLUMNAS_CIERRE[campo]: datos[campo] for campo in campos})
    )


# --- Cierre: cuentas y creditos que siguen en la oficina ---------------------------
def _sin_cerrar(id_agencia: str) -> Any:
    return (_CUENTA.c.IdAgencia == id_agencia) & (_CUENTA.c.Estado != "Cerrada")


def cuentas_asignadas(conn: Connection, id_agencia: str) -> tuple[int, list[Fila]]:
    """Cuentas no cerradas, en cualquier estado: total y las primeras 200."""
    total = conn.execute(
        select(func.count())
        .select_from(_CUENTA)
        .where(_sin_cerrar(id_agencia))
        .with_hint(_CUENTA, "WITH (HOLDLOCK)", dialect_name="mssql")
    ).scalar_one()
    filas = conn.execute(
        select(
            _CUENTA.c.IdCuenta.label("id_cuenta"),
            _CUENTA.c.NumeroCuenta.label("numero_cuenta"),
            _CUENTA.c.Estado.label("estado"),
        )
        .where(_sin_cerrar(id_agencia))
        .order_by(_CUENTA.c.IdCuenta)
        .limit(200)
    ).mappings()
    return int(total), [dict(f) for f in filas]


def tiene_creditos_vigentes(conn: Connection, id_agencia: str) -> bool:
    consulta = (
        select(_CREDITO.c.IdAgencia)
        .where(
            _CREDITO.c.IdAgencia == id_agencia,
            _CREDITO.c.Estado.in_(("Vigente", "Vencido")),
        )
        .limit(1)
        .with_hint(_CREDITO, "WITH (HOLDLOCK)", dialect_name="mssql")
    )
    return conn.execute(consulta).first() is not None


# --- Operaciones en curso que impiden cerrar (no la desactivacion) ----------------
def operaciones_en_curso(conn: Connection, id_agencia: str) -> list[str]:
    consultas = {
        "solicitudes de crédito pendientes": (
            _SOLICITUD,
            ("REGISTRADA", "REVISION_MANUAL", "APROBADA"),
        ),
        "órdenes interbancarias en curso": (_ORDEN, ("Creada", "Aprobada", "Enviada")),
        "interbancarias recibidas sin aplicar": (
            _RECIBIDA,
            ("Pendiente", "EnTransito"),
        ),
        "asientos manuales pendientes": (
            _ASIENTO,
            ("BORRADOR", "PENDIENTE_APROBACION"),
        ),
    }
    tarjetas = (
        select(_APROBACION_TARJETA.c.IdAgencia)
        .where(
            _APROBACION_TARJETA.c.IdAgencia == id_agencia,
            _APROBACION_TARJETA.c.Conciliada == 0,
        )
        .limit(1)
        .with_hint(_APROBACION_TARJETA, "WITH (HOLDLOCK)", dialect_name="mssql")
    )
    pendientes = [
        nombre
        for nombre, (tabla, estados) in consultas.items()
        if conn.execute(
            select(tabla.c.IdAgencia)
            .where(tabla.c.IdAgencia == id_agencia, tabla.c.Estado.in_(estados))
            .limit(1)
            .with_hint(tabla, "WITH (HOLDLOCK)", dialect_name="mssql")
        ).first()
        is not None
    ]
    # La aprobación compara la oficina guardada con la de la cola: no se mueve a medias
    if conn.execute(tarjetas).first() is not None:
        pendientes.append("solicitudes de tarjeta pendientes")
    return pendientes


# --- Dependencias que impiden desactivar ------------------------------------------
# Recursos activos y operaciones en curso, no historial. Solo columnas y valores que
# ya usan los módulos dueños (anexo B y su código): Caja ('ABIERTA', Estado bit),
# Boveda/ATM ('A'), Cuentas ('Activa'), Credito ('PENDIENTE'). HOLDLOCK: una nueva
# jornada, caja, asignación o cuenta en la agencia espera a que termine el cambio.
DEPENDENCIAS_ACTIVAS: dict[str, str] = {
    "jornadas abiertas": (
        "SELECT TOP (1) 1 FROM Caja.JornadasCaja WITH (HOLDLOCK) "
        "WHERE IdAgencia = :id AND Estado = 'ABIERTA'"
    ),
    "cajas físicas activas": (
        "SELECT TOP (1) 1 FROM Caja.CajaFisica WITH (HOLDLOCK) "
        "WHERE IdAgencia = :id AND Estado = 1"
    ),
    "bóvedas activas": (
        "SELECT TOP (1) 1 FROM Boveda.Boveda WITH (HOLDLOCK) "
        "WHERE IdAgencia = :id AND Estado = 'A'"
    ),
    "ATM activos": (
        "SELECT TOP (1) 1 FROM ATM.ATM WITH (HOLDLOCK) "
        "WHERE IdAgencia = :id AND Estado = 'A'"
    ),
    "cuentas activas": (
        "SELECT TOP (1) 1 FROM Cuentas.Cuenta WITH (HOLDLOCK) "
        "WHERE IdAgencia = :id AND Estado = 'Activa'"
    ),
    "desembolsos de crédito pendientes": (
        "SELECT TOP (1) 1 FROM Credito.CreditoDesembolso WITH (HOLDLOCK) "
        "WHERE IdAgencia = :id AND Estado = 'PENDIENTE'"
    ),
}


def dependencias_activas(conn: Connection, id_agencia: str) -> list[str]:
    """Nombres (en el orden de DEPENDENCIAS_ACTIVAS) de lo que sigue activo en
    CooperativaDB. Los cajeros vigentes se comprueban en SeguridadDB (E1-04)."""
    return [
        nombre
        for nombre, sql in DEPENDENCIAS_ACTIVAS.items()
        if conn.execute(text(sql), {"id": id_agencia}).first() is not None
    ]


# Compatibilidad con endpoint de estado y guard de asignación existentes.
def bloquear_agencia(conn: Connection, id_agencia: str) -> dict[str, Any] | None:
    fila = (
        conn.execute(
            text("""
            SELECT IdAgencia AS id_agencia, Estado AS estado
            FROM Organizacion.Agencia WITH (UPDLOCK, HOLDLOCK)
            WHERE IdAgencia = :id
        """),
            {"id": id_agencia},
        )
        .mappings()
        .one_or_none()
    )
    return dict(fila) if fila is not None else None


def actualizar_estado(
    conn: Connection, id_agencia: str, anterior: str, nuevo: str
) -> bool:
    resultado = conn.execute(
        text("""
            UPDATE Organizacion.Agencia SET Estado = :nuevo
            WHERE IdAgencia = :id AND Estado = :anterior
        """),
        {"id": id_agencia, "anterior": anterior, "nuevo": nuevo},
    )
    return resultado.rowcount == 1


def obtener_presentacion_entidad(conn: Connection) -> dict[str, Any] | None:
    """Solo datos públicos: no selecciona RUC, representante ni auditoría."""
    fila = (
        conn.execute(
            select(
                _TABLA_ENTIDAD.c.NombreComercial.label("nombre_comercial"),
                _TABLA_ENTIDAD.c.RazonSocial.label("razon_social"),
                _TABLA_ENTIDAD.c.SitioWeb.label("sitio_web"),
            ).where(_TABLA_ENTIDAD.c.IdEntidad == id_entidad_actual())
        )
        .mappings()
        .one_or_none()
    )
    return dict(fila) if fila is not None else None


def obtener_entidad(
    conn: Connection, *, bloquear: bool = False
) -> dict[str, Any] | None:
    consulta = select(
        *(
            _TABLA_ENTIDAD.c[nombre].label(campo)
            for campo, nombre in _COLUMNAS_ENTIDAD.items()
        )
    ).where(_TABLA_ENTIDAD.c.IdEntidad == id_entidad_actual())
    if bloquear:
        consulta = consulta.with_hint(
            _TABLA_ENTIDAD, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql"
        )
    fila = conn.execute(consulta).mappings().one_or_none()
    return dict(fila) if fila is not None else None


def actualizar_entidad(
    conn: Connection, cambios: dict[str, Any], modificado_por: int
) -> None:
    """Actualiza únicamente columnas permitidas mediante parámetros de SQLAlchemy."""
    valores = {
        _COLUMNAS_ENTIDAD[campo]: _valor_entidad(valor)
        for campo, valor in cambios.items()
        if campo in _CAMPOS_EDITABLES_ENTIDAD
    }
    valores["ModificadoPor"] = modificado_por
    conn.execute(
        update(_TABLA_ENTIDAD)
        .where(_TABLA_ENTIDAD.c.IdEntidad == id_entidad_actual())
        .values(valores)
    )


def insertar_entidad(
    conn: Connection, datos: dict[str, Any], modificado_por: int
) -> None:
    """El ID es el de la entidad en curso y FechaRegistro viene del DEFAULT de SQL Server."""
    valores = {
        _COLUMNAS_ENTIDAD[campo]: _valor_entidad(valor)
        for campo, valor in datos.items()
        if campo in _CAMPOS_EDITABLES_ENTIDAD
    }
    valores["IdEntidad"] = id_entidad_actual()
    valores["ModificadoPor"] = modificado_por
    conn.execute(insert(_TABLA_ENTIDAD).values(valores))
