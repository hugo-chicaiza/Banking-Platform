"""CLI-I02.3 · Reglas para unir dos fichas de la misma persona."""

import hashlib
import json
from datetime import date
from typing import Any, NamedTuple

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.csv import enmascarar_documento
from app.core.database.db import get_engine
from app.modules.clientes import correos, fusion_movimiento, repository
from app.modules.clientes.schemas import (
    CantidadesFicha,
    ComparacionFichas,
    EstadoCliente,
    FichaComparada,
    ImpedimentoFusion,
)

_NIVELES = {"Bajo": 0, "Medio": 1, "Alto": 2}
_RESULTADOS = {"Aprobado": 0, "Observado": 1, "Rechazado": 2}
_RESTRICCION = {"Suspendido": 1, "Bloqueado": 2}

_MENSAJES = {
    "TIPOS_DISTINTOS": "No se puede unir una persona con una empresa.",
    "REPETIDA_CERRADA": "La ficha repetida ya está eliminada.",
    "PRINCIPAL_CERRADA": "La ficha principal está eliminada o cerrada.",
    "PRINCIPAL_MENOS_ACTIVA": "Elija como principal la ficha que está activa.",
    "GARANTIA_ENTRE_FICHAS": "Una de las fichas es garante de un crédito de la otra.",
    "CREDITO_EN_TRAMITE": "Una de las fichas tiene una solicitud de crédito en trámite.",
    "REVISION_PENDIENTE": "Una de las fichas tiene una revisión pendiente.",
    "RELACION_ENTRE_FICHAS": "Las dos fichas tienen una relación vigente entre sí.",
    "RESPONSABLES_DISTINTOS": "Cada ficha tiene un tutor o representante legal distinto.",
    "MISMA_EMPRESA": "Las dos fichas representan a la misma empresa.",
    "MISMO_CARGO": "Las dos fichas ocupan un cargo que una persona no puede tener dos veces.",
    "ABSORCION_EN_CURSO": "Una de las fichas viene de una absorción sin confirmar.",
    "APROBACION_EN_CURSO": "Una de las fichas tiene una solicitud pendiente de aprobación.",
}


class Ficha(NamedTuple):
    datos: dict[str, Any]
    productos: dict[str, list[int]]

    @property
    def id(self) -> int:
        return int(self.datos["id_cliente"])

    @property
    def estado(self) -> EstadoCliente:
        return self.datos["estado"]

    @property
    def documento(self) -> str:
        return enmascarar_documento(self.datos["identificacion"])

    def huella(self) -> str:
        """Lo que vio quien pidió unir: si cambia, hay que volver a pedirlo."""
        contenido = json.dumps(
            [self.datos, self.productos],
            sort_keys=True,
            default=str,
            separators=(",", ":"),
        )
        return hashlib.sha256(contenido.encode()).hexdigest()


def leer(conn: Connection, id_cliente: int) -> Ficha:
    datos = (
        conn.execute(
            text("""
        SELECT IdCliente AS id_cliente, Estado AS estado, TipoCliente AS tipo_cliente,
               Identificacion AS identificacion, TipoDocumento AS tipo_documento,
               Nombres AS nombres, Apellidos AS apellidos, RazonSocial AS razon_social,
               FechaNacimiento AS fecha_nacimiento, Email AS email, CreadoPor AS creado_por,
               IdAgenciaRegistro AS agencia, FechaRegistro AS fecha_registro
        FROM Clientes.Cliente WHERE IdCliente = :id
    """),
            {"id": id_cliente},
        )
        .mappings()
        .first()
    )
    if datos is None:
        raise problema(404, "CLIENTE_NO_ENCONTRADO", "No se encontró el cliente.")
    return Ficha(dict(datos), _productos(conn, id_cliente))


def leer_ambas(
    conn: Connection, id_repetida: int, id_principal: int, *, bloquear: bool = False
) -> tuple[Ficha, Ficha]:
    if id_repetida == id_principal:
        raise problema(422, "MISMA_FICHA", "Elija dos fichas distintas.")
    if bloquear:
        # Siempre en el mismo orden, para que dos uniones a la vez no se bloqueen.
        for id_cliente in sorted((id_repetida, id_principal)):
            repository.bloquear_cliente(conn, id_cliente)
    return leer(conn, id_repetida), leer(conn, id_principal)


def _productos(conn: Connection, id_cliente: int) -> dict[str, list[int]]:
    filas = conn.execute(
        text("""
        SET NOCOUNT ON;
        DECLARE @id int = :id;
        SELECT 'cuentas' AS Clase, CAST(IdCuenta AS bigint) AS Id FROM Cuentas.Cuenta WHERE IdCliente = @id
        UNION ALL SELECT 'tarjetas', IdTarjeta FROM Tarjeta.Tarjeta WHERE IdCliente = @id
        UNION ALL SELECT 'creditos', IdCredito FROM Credito.Credito WHERE IdCliente = @id
        UNION ALL SELECT 'solicitudes', IdSolicitud FROM Credito.CreditoSolicitud WHERE IdCliente = @id
        UNION ALL SELECT 'garantias', IdGarante FROM Credito.Garante WHERE IdCliente = @id
        UNION ALL SELECT 'documentos', IdDocumento FROM Clientes.ClienteDocumento WHERE IdCliente = @id
        UNION ALL SELECT 'relaciones', IdRelacion FROM Clientes.ClienteRelacion
            WHERE IdCliente = @id OR IdClienteRelacionado = @id
        UNION ALL SELECT 'autorizaciones', IdCuentaAutorizado FROM Cuentas.CuentaAutorizado
            WHERE IdClienteAutorizado = @id
        ORDER BY Clase, Id
    """),
        {"id": id_cliente},
    ).all()
    productos: dict[str, list[int]] = {
        clase: [] for clase in CantidadesFicha.model_fields
    }
    for clase, id_producto in filas:
        productos[clase].append(int(id_producto))
    return productos


def impedimentos(
    conn: Connection,
    repetida: Ficha,
    principal: Ficha,
    hoy: date,
    *,
    excluir: int | None = None,
) -> list[str]:
    """Códigos de todo lo que impide unir, no sólo el primero."""
    encontrados = _por_estado(repetida, principal)
    fila = (
        conn.execute(
            _IMPEDIMENTOS,
            {"repetida": repetida.id, "principal": principal.id, "hoy": hoy},
        )
        .mappings()
        .one()
    )
    encontrados += [codigo for codigo, hay in fila.items() if hay]
    if _aprobaciones_en_curso(conn, repetida, principal, excluir):
        encontrados.append("APROBACION_EN_CURSO")
    return encontrados


def _por_estado(repetida: Ficha, principal: Ficha) -> list[str]:
    encontrados = []
    if repetida.datos["tipo_cliente"] != principal.datos["tipo_cliente"]:
        encontrados.append("TIPOS_DISTINTOS")
    if repetida.estado == "Eliminado":
        encontrados.append("REPETIDA_CERRADA")
    if principal.estado in {"Eliminado", "Cerrado"}:
        encontrados.append("PRINCIPAL_CERRADA")
    elif (principal.estado == "Pendiente" and repetida.estado != "Pendiente") or (
        principal.estado == "Inactivo" and repetida.estado == "Activo"
    ):
        encontrados.append("PRINCIPAL_MENOS_ACTIVA")
    return encontrados


_IMPEDIMENTOS = text("""
SET NOCOUNT ON;
DECLARE @repetida int = :repetida, @principal int = :principal, @hoy date = :hoy;
DECLARE @numero TABLE (IdCliente int NOT NULL, Numero varchar(20) COLLATE DATABASE_DEFAULT NOT NULL);
INSERT @numero (IdCliente, Numero)
SELECT IdCliente, Identificacion FROM Clientes.Cliente WHERE IdCliente IN (@repetida, @principal)
UNION SELECT IdCliente, Numero FROM Clientes.ClienteDocumento
WHERE IdCliente IN (@repetida, @principal) AND Estado <> 'ANULADO';
SELECT
    CASE WHEN EXISTS (
        SELECT 1 FROM Credito.CreditoSolicitud AS s
        JOIN Credito.Garante AS g ON EXISTS (
                SELECT 1 FROM Credito.CreditoGarante AS cg
                WHERE cg.IdSolicitud = s.IdSolicitud AND cg.IdGarante = g.IdGarante AND cg.Estado = 'Activo')
            OR g.IdGarante = s.IdGarante AND NOT EXISTS (
                SELECT 1 FROM Credito.CreditoGarante AS cg
                WHERE cg.IdSolicitud = s.IdSolicitud AND cg.IdGarante = s.IdGarante)
        WHERE s.IdCliente IN (@repetida, @principal)
          AND (g.IdCliente IN (@repetida, @principal) AND g.IdCliente <> s.IdCliente
               OR EXISTS (SELECT 1 FROM @numero AS n
                          WHERE n.IdCliente <> s.IdCliente
                            AND (n.Numero = g.Identificacion OR n.Numero = CONCAT(g.Identificacion, '001')
                                 OR g.Identificacion = CONCAT(n.Numero, '001'))))
    ) THEN 1 ELSE 0 END AS GARANTIA_ENTRE_FICHAS,
    CASE WHEN EXISTS (
        SELECT 1 FROM Credito.CreditoSolicitud
        WHERE IdCliente IN (@repetida, @principal) AND Estado IN ('REGISTRADA', 'REVISION_MANUAL', 'APROBADA')
    ) THEN 1 ELSE 0 END AS CREDITO_EN_TRAMITE,
    CASE WHEN EXISTS (
        SELECT 1 FROM Transacciones.OperacionInusual
        WHERE IdCliente IN (@repetida, @principal) AND Estado = 'Pendiente'
    ) THEN 1 ELSE 0 END AS REVISION_PENDIENTE,
    CASE WHEN EXISTS (
        SELECT 1 FROM Clientes.ClienteRelacion
        WHERE (IdCliente = @repetida AND IdClienteRelacionado = @principal
               OR IdCliente = @principal AND IdClienteRelacionado = @repetida)
          AND (FechaFin IS NULL OR FechaFin >= @hoy)
    ) THEN 1 ELSE 0 END AS RELACION_ENTRE_FICHAS,
    CASE WHEN EXISTS (
        SELECT 1 FROM Clientes.ClienteRelacion AS r
        JOIN Clientes.ClienteRelacion AS p
          ON p.IdCliente = @principal AND p.TipoRelacion = r.TipoRelacion
         AND p.IdClienteRelacionado <> r.IdClienteRelacionado
         AND (p.FechaFin IS NULL OR p.FechaFin >= @hoy)
        WHERE r.IdCliente = @repetida AND r.TipoRelacion IN ('Tutor', 'RepresentanteLegal')
          AND (r.FechaFin IS NULL OR r.FechaFin >= @hoy)
    ) THEN 1 ELSE 0 END AS RESPONSABLES_DISTINTOS,
    CASE WHEN EXISTS (
        SELECT 1 FROM Clientes.RepresentanteEmpresarial AS r
        JOIN Clientes.RepresentanteEmpresarial AS p
          ON p.IdVersion = r.IdVersion AND p.IdRepresentante = @principal
        JOIN Clientes.RepresentacionEmpresarial AS v ON v.IdVersion = r.IdVersion
        WHERE r.IdRepresentante = @repetida AND (v.FechaFin IS NULL OR v.FechaFin >= @hoy)
    ) THEN 1 ELSE 0 END AS MISMA_EMPRESA,
    -- Las mismas plazas que organizacion/gobierno.py: un vocal lo es de un solo consejo y, en lo
    -- demás, se ocupa un puesto por órgano. El secretario puede no ser vocal.
    CASE WHEN EXISTS (
        SELECT 1 FROM (
            SELECT IdCliente, IdOrgano, Cargo FROM Organizacion.MiembroGobierno
            WHERE IdCliente = @repetida AND FechaAnulacionUTC IS NULL AND FechaCese IS NULL
            UNION ALL
            SELECT IdCliente, IdOrgano, Dignidad FROM Organizacion.DignidadGobierno
            WHERE IdCliente = @repetida AND IdMiembro IS NULL AND FechaAnulacionUTC IS NULL AND Hasta IS NULL
        ) AS r
        JOIN (
            SELECT IdCliente, IdOrgano, Cargo FROM Organizacion.MiembroGobierno
            WHERE IdCliente = @principal AND FechaAnulacionUTC IS NULL AND FechaCese IS NULL
            UNION ALL
            SELECT IdCliente, IdOrgano, Dignidad FROM Organizacion.DignidadGobierno
            WHERE IdCliente = @principal AND IdMiembro IS NULL AND FechaAnulacionUTC IS NULL AND Hasta IS NULL
        ) AS p ON p.IdOrgano = r.IdOrgano OR p.Cargo = 'Vocal' AND r.Cargo = 'Vocal'
    ) THEN 1 ELSE 0 END AS MISMO_CARGO,
    CASE WHEN EXISTS (
        SELECT 1 FROM Sistema.AbsorcionNumero AS n
        JOIN Sistema.Absorcion AS a ON a.IdAbsorcion = n.IdAbsorcion
        WHERE n.IdCliente IN (@repetida, @principal) AND a.Estado IN ('BORRADOR', 'SIMULADA')
    ) THEN 1 ELSE 0 END AS ABSORCION_EN_CURSO;
""")


def _aprobaciones_en_curso(
    conn: Connection, repetida: Ficha, principal: Ficha, excluir: int | None
) -> bool:
    objetivos = [
        {"clase": clase, "id": str(id_objetivo)}
        for ficha in (repetida, principal)
        for clase, ids in (
            ("cliente", [ficha.id]),
            ("cuenta", ficha.productos["cuentas"]),
            ("tarjeta", ficha.productos["tarjetas"]),
            ("credito", ficha.productos["solicitudes"]),
        )
        for id_objetivo in ids
    ]
    with get_engine("seguridad").connect() as seguridad:
        if seguridad.execute(
            text("""
            SET NOCOUNT ON;
            DECLARE @excluir bigint = :excluir;
            DECLARE @objetivo TABLE (Clase varchar(10) COLLATE DATABASE_DEFAULT NOT NULL,
                                     Id varchar(20) COLLATE DATABASE_DEFAULT NOT NULL);
            INSERT @objetivo (Clase, Id)
            SELECT Clase, Id FROM OPENJSON(:objetivos)
                WITH (Clase varchar(10) '$.clase', Id varchar(20) '$.id');
            SELECT TOP (1) 1
            FROM Seguridad.SolicitudAprobacion AS s
            JOIN @objetivo AS o
              ON o.Clase = 'cliente' AND s.IdObjetivo = o.Id AND s.TipoObjetivo IN (
                    'Cliente', 'ClienteDocumento', 'ClienteEstado', 'ClienteExcepcion',
                    'ClienteFusion',
                    'ClienteReevaluacionRiesgo', 'ClienteReincorporacion', 'ClienteRiesgo')
              OR o.Clase = 'cuenta' AND s.IdObjetivo = o.Id
                    AND s.TipoObjetivo IN ('Cuenta', 'CuentaRetencion')
              OR o.Clase = 'cuenta' AND s.TipoObjetivo = 'Retencion' AND s.IdObjetivo LIKE o.Id + '[:]%'
              OR o.Clase = 'tarjeta' AND s.TipoObjetivo = 'Tarjeta' AND s.IdObjetivo = o.Id
              OR o.Clase = 'credito' AND s.TipoObjetivo = 'DesembolsoCredito' AND s.IdObjetivo = o.Id
            WHERE s.EnCurso = 1 AND (@excluir IS NULL OR s.IdSolicitud <> @excluir)
        """),
            {"objetivos": json.dumps(objetivos), "excluir": excluir},
        ).scalar():
            return True
        transacciones = (
            seguridad.execute(
                text("""
                SELECT IdObjetivo FROM Seguridad.SolicitudAprobacion
                WHERE TipoObjetivo = 'Transaccion' AND EnCurso = 1
            """)
            )
            .scalars()
            .all()
        )
    ids = [int(t) for t in transacciones if str(t).isdigit()]
    if not ids:
        return False
    return bool(
        conn.execute(
            text("""
            SELECT TOP (1) 1 FROM Transacciones.Transaccion AS t
            JOIN Cuentas.Cuenta AS c ON c.IdCuenta = t.IdCuenta
            JOIN OPENJSON(:ids) WITH (Id bigint '$') AS o ON o.Id = t.IdTransaccion
            WHERE c.IdCliente IN (:repetida, :principal)
        """),
            {
                "ids": json.dumps(ids),
                "repetida": repetida.id,
                "principal": principal.id,
            },
        ).scalar()
    )


def exigir(codigos: list[str]) -> None:
    if codigos:
        raise problema(
            409,
            "FICHAS_NO_SE_PUEDEN_UNIR",
            "Las fichas no se pueden unir todavía.",
            bloqueos=[_MENSAJES[codigo] for codigo in codigos],
        )


def estado_resultante(repetida: Ficha, principal: Ficha) -> EstadoCliente:
    """Un bloqueo de la ficha repetida no se pierde al unirla."""
    if _RESTRICCION.get(repetida.estado, 0) > _RESTRICCION.get(principal.estado, 0):
        return repetida.estado
    return principal.estado


def exige_reevaluar(conn: Connection, repetida: Ficha, principal: Ficha) -> bool:
    """El riesgo de la repetida supera en algo al que decidió la ficha principal."""
    otra = _riesgo(conn, repetida.id)
    actual = _riesgo(conn, principal.id)
    if otra is None or actual is None:
        return False
    return (
        _NIVELES[otra["nivel_riesgo_laft"]] > _NIVELES[actual["nivel_riesgo_laft"]]
        or _RESULTADOS[otra["resultado_evaluacion"]]
        > _RESULTADOS[actual["resultado_evaluacion"]]
        or bool(otra["es_pep"]) > bool(actual["es_pep"])
        or bool(otra["tiene_antecedentes"]) > bool(actual["tiene_antecedentes"])
        or not set(otra["antecedentes"]) <= set(actual["antecedentes"])
    )


def _riesgo(conn: Connection, id_cliente: int) -> dict[str, Any] | None:
    vigentes = repository.listar_evaluaciones_riesgo(
        conn, id_cliente, solo_vigente=True
    )
    return vigentes[0] if vigentes else None


def comparar(
    conn: Connection, id_repetida: int, id_principal: int, hoy: date
) -> ComparacionFichas:
    """Lo que se ve antes de pedir la unión, con las mismas reglas que la aprueban."""
    repetida, principal = leer_ambas(conn, id_repetida, id_principal)
    return ComparacionFichas(
        repetida=_comparada(repetida),
        principal=_comparada(principal),
        estado_resultante=estado_resultante(repetida, principal),
        reevaluar_riesgo=exige_reevaluar(conn, repetida, principal),
        impedimentos=[
            ImpedimentoFusion(codigo=codigo, mensaje=_MENSAJES[codigo])
            for codigo in impedimentos(conn, repetida, principal, hoy)
        ],
    )


def _comparada(ficha: Ficha) -> FichaComparada:
    datos = ficha.datos
    nombre = datos["razon_social"] or " ".join(
        parte for parte in (datos["nombres"], datos["apellidos"]) if parte
    )
    return FichaComparada(
        id_cliente=ficha.id,
        tipo_cliente=datos["tipo_cliente"],
        nombre=nombre,
        tipo_documento=datos["tipo_documento"],
        documento=ficha.documento,
        estado=ficha.estado,
        id_agencia_registro=datos["agencia"],
        fecha_registro=datos["fecha_registro"],
        cantidades=cantidades(ficha),
    )


def cantidades(*fichas: Ficha) -> CantidadesFicha:
    return CantidadesFicha(
        **{
            clase: sum(len(ficha.productos[clase]) for ficha in fichas)
            for clase in CantidadesFicha.model_fields
        }
    )


def unir(
    conn: Connection,
    repetida: Ficha,
    principal: Ficha,
    *,
    motivo: str,
    solicitado_por: int,
    aprobado_por: int,
    direccion_ip: str,
    id_solicitud: int,
    hoy: date,
) -> None:
    reevaluar = exige_reevaluar(conn, repetida, principal)
    resumen = fusion_movimiento.mover(
        conn,
        principal=principal.id,
        repetida=repetida.id,
        fecha=hoy,
        actor=solicitado_por,
        id_solicitud=id_solicitud,
        maximo_correos=correos.maximo_secundarios(conn),
    )
    conn.execute(
        text("""
        INSERT INTO Clientes.PersonaFusion
            (IdClientePrincipal, IdClienteRepetido, IdSolicitud, SolicitadoPor, AprobadoPor, Motivo, Resumen)
        VALUES (:principal, :repetida, :solicitud, :solicitado_por, :aprobado_por, :motivo, :resumen)
    """),
        {
            "principal": principal.id,
            "repetida": repetida.id,
            "solicitud": id_solicitud,
            "solicitado_por": solicitado_por,
            "aprobado_por": aprobado_por,
            "motivo": motivo,
            "resumen": json.dumps(
                {
                    "v": 1,
                    "estadoRepetida": repetida.estado,
                    "estadoPrincipal": principal.estado,
                    "tablas": resumen,
                }
            ),
        },
    )

    def historial(id_cliente: int, campo: str, antes: str | None, despues: str) -> None:
        repository.insertar_historial_cliente(
            conn,
            id_cliente=id_cliente,
            tipo_operacion="U",
            campo=campo,
            modificado_por=solicitado_por,
            direccion_ip=direccion_ip,
            observaciones=repository.observaciones_cambio(
                antes, despues, "Unión de fichas"
            ),
            valor_anterior=antes,
            valor_nuevo=despues,
            id_solicitud=id_solicitud,
        )

    historial(repetida.id, "Estado", repetida.estado, "Eliminado")
    historial(repetida.id, "FichaUnida", None, str(principal.id))
    historial(principal.id, "FichaUnida", None, str(repetida.id))
    estado = estado_resultante(repetida, principal)
    if estado != principal.estado:
        repository.actualizar_estado_cliente(
            conn, principal.id, estado, motivo="Heredado de la ficha unida"
        )
        historial(principal.id, "Estado", principal.estado, estado)
    if reevaluar:
        _pedir_reevaluacion(conn, principal.id, solicitado_por, id_solicitud)


def cerrar_repetida(conn: Connection, repetida: Ficha, principal: Ficha) -> None:
    """Va antes de mover: desde aquí nadie más registra algo en la ficha repetida."""
    repository.actualizar_estado_cliente(
        conn, repetida.id, "Eliminado", motivo=f"Unida a la ficha {principal.id}"
    )


def _pedir_reevaluacion(
    conn: Connection, id_cliente: int, solicitado_por: int, id_solicitud: int
) -> None:
    turno = repository.estado_evaluacion_riesgo(conn, id_cliente)
    repository.invalidar_riesgos_cliente(conn, id_cliente)
    if turno["evaluado"] and turno["id_apertura"] is None:
        repository.registrar_reevaluacion_riesgo(
            conn,
            id_cliente,
            motivo="La ficha unida tenía un riesgo mayor",
            solicitado_por=solicitado_por,
            id_solicitud=id_solicitud,
        )
