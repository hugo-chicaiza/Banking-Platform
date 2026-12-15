"""Regla de representación y constancias para el alta empresarial (#39 y #387)."""

from datetime import date, datetime, timedelta
from typing import Annotated

from pydantic import ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.clientes.relaciones import validar_persona_relacionada

Identificador = Annotated[int, Field(strict=True, gt=0, le=2**31 - 1)]
Referencia = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)
]
Etiqueta = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]


class RespaldoRepresentacion(CamelModel):
    model_config = ConfigDict(extra="forbid")

    tipo: Etiqueta
    referencia: Referencia


class RepresentanteAcreditado(CamelModel):
    model_config = ConfigDict(extra="forbid")

    id_cliente: Identificador
    cargo: Etiqueta
    respaldo: RespaldoRepresentacion
    fecha_nombramiento: date
    fin_periodo: date | None = None
    respaldo_continuidad: RespaldoRepresentacion | None = None
    id_archivo_soporte: int | None = Field(default=None, gt=0, le=2**53 - 1)
    id_archivo_continuidad: int | None = Field(default=None, gt=0, le=2**53 - 1)

    @model_validator(mode="after")
    def validar_periodo(self) -> "RepresentanteAcreditado":
        if self.fin_periodo is not None and self.fin_periodo < self.fecha_nombramiento:
            raise ValueError("El período termina antes del nombramiento.")
        if (
            self.id_archivo_continuidad is not None
            and self.respaldo_continuidad is None
        ):
            raise ValueError(
                "El archivo de continuidad requiere su referencia documental."
            )
        return self


class ReglaRepresentacion(CamelModel):
    model_config = ConfigDict(extra="forbid")

    fecha_efectiva: date
    representantes: list[RepresentanteAcreditado]
    minimo_firmantes: Annotated[int, Field(strict=True, gt=0)]
    obligatorios: list[Identificador] = Field(default_factory=list)

    def adjuntos(self) -> set[int]:
        return {
            archivo
            for persona in self.representantes
            for archivo in (persona.id_archivo_soporte, persona.id_archivo_continuidad)
            if archivo is not None
        }

    @model_validator(mode="after")
    def validar_combinacion(self) -> "ReglaRepresentacion":
        acreditados = {persona.id_cliente for persona in self.representantes}
        obligatorios = set(self.obligatorios)
        if len(acreditados) != len(self.representantes):
            raise ValueError("Cada representante puede figurar una sola vez.")
        if (
            len(obligatorios) != len(self.obligatorios)
            or not obligatorios <= acreditados
        ):
            raise ValueError(
                "Las personas obligatorias deben ser representantes distintos."
            )
        if acreditados and not len(obligatorios) <= self.minimo_firmantes <= len(
            acreditados
        ):
            raise ValueError("El mínimo debe incluir a las personas obligatorias.")
        return self


class ConstanciaFirma(CamelModel):
    model_config = ConfigDict(extra="forbid")

    id_firmante: Identificador
    fecha_firma: date
    respaldo: RespaldoRepresentacion


class ConsentimientoEmpresarial(CamelModel):
    model_config = ConfigDict(extra="forbid")

    version_texto: Etiqueta
    firmas: list[ConstanciaFirma]


class VersionRepresentacion(CamelModel):
    id_version: int
    fecha_inicio: date
    fecha_fin: date | None
    minimo_firmantes: int
    registrado_por: int
    fecha_registro: datetime
    representantes: list[RepresentanteAcreditado] = Field(default_factory=list)
    nombres: dict[int, str] = Field(default_factory=dict)
    obligatorios: list[Identificador] = Field(default_factory=list)
    consentimiento: ConsentimientoEmpresarial | None = None
    admite_archivos: bool = False


class CambioRepresentacion(ReglaRepresentacion):
    id_version_anterior: Identificador


def listar_versiones(
    conn: Connection, id_cliente: int, agencia: str | None
) -> list[VersionRepresentacion]:
    parametros = {"cliente": id_cliente, "agencia": agencia}
    ficha = conn.execute(
        text("""
            SELECT 1 FROM Clientes.Cliente
            WHERE IdCliente=:cliente AND TipoCliente='Juridico'
              AND (:agencia IS NULL OR IdAgenciaRegistro=:agencia)
        """),
        parametros,
    ).scalar_one_or_none()
    if ficha is None:
        raise problema(
            404, "CLIENTE_NO_ENCONTRADO", "No se encontró la ficha empresarial."
        )
    filas = conn.execute(
        text("""
            SELECT IdVersion AS id_version, FechaInicio AS fecha_inicio, FechaFin AS fecha_fin,
                   MinimoFirmantes AS minimo_firmantes, RegistradoPor AS registrado_por,
                   FechaRegistro AS fecha_registro
            FROM Clientes.RepresentacionEmpresarial
            WHERE IdCliente=:cliente
            ORDER BY FechaInicio DESC, IdVersion DESC
        """),
        {"cliente": id_cliente},
    ).mappings()
    versiones = {
        fila["id_version"]: VersionRepresentacion.model_validate(fila) for fila in filas
    }
    miembros = conn.execute(
        text("""
        SELECT r.*, c.Nombres, c.Apellidos
        FROM Clientes.RepresentanteEmpresarial r
        JOIN Clientes.RepresentacionEmpresarial v ON v.IdVersion=r.IdVersion
        JOIN Clientes.Cliente c ON c.IdCliente=r.IdRepresentante
        WHERE v.IdCliente=:cliente ORDER BY r.IdRepresentante
    """),
        {"cliente": id_cliente},
    ).mappings()
    for miembro in miembros:
        version = versiones.get(miembro["IdVersion"])
        if version is None:
            continue
        version.admite_archivos = (
            "IdArchivoSoporte" in miembro and "IdArchivoContinuidad" in miembro
        )
        persona = miembro["IdRepresentante"]
        version.nombres[persona] = " ".join(
            filter(None, (miembro["Nombres"], miembro["Apellidos"]))
        )
        if miembro["Obligatorio"]:
            version.obligatorios.append(persona)
        version.representantes.append(
            RepresentanteAcreditado(
                id_cliente=persona,
                cargo=miembro["Cargo"],
                fecha_nombramiento=miembro["FechaNombramiento"],
                fin_periodo=miembro["FinPeriodo"],
                respaldo=RespaldoRepresentacion(
                    tipo=miembro["TipoRespaldo"], referencia=miembro["Respaldo"]
                ),
                respaldo_continuidad=RespaldoRepresentacion(
                    tipo=miembro["TipoRespaldoContinuidad"],
                    referencia=miembro["RespaldoContinuidad"],
                )
                if miembro["RespaldoContinuidad"]
                else None,
                id_archivo_soporte=miembro.get("IdArchivoSoporte"),
                id_archivo_continuidad=miembro.get("IdArchivoContinuidad"),
            )
        )
    firmas = conn.execute(
        text("""
        SELECT f.* FROM Clientes.ConsentimientoEmpresarial f
        JOIN Clientes.RepresentacionEmpresarial v ON v.IdVersion=f.IdVersion
        WHERE v.IdCliente=:cliente ORDER BY f.IdFirmante
    """),
        {"cliente": id_cliente},
    ).mappings()
    for firma in firmas:
        version = versiones.get(firma["IdVersion"])
        if version is None:
            continue
        if version.consentimiento is None:
            version.consentimiento = ConsentimientoEmpresarial(
                version_texto=firma["VersionTexto"], firmas=[]
            )
        version.consentimiento.firmas.append(
            ConstanciaFirma(
                id_firmante=firma["IdFirmante"],
                fecha_firma=firma["FechaFirma"],
                respaldo=RespaldoRepresentacion(
                    tipo=firma["TipoRespaldo"], referencia=firma["Respaldo"]
                ),
            )
        )
    return list(versiones.values())


def validar_firmas(
    regla: ReglaRepresentacion, consentimiento: ConsentimientoEmpresarial, fecha: date
) -> None:
    """Comprueba la combinación. El servicio verifica las fichas y la versión vigente."""
    if regla.fecha_efectiva > fecha or any(
        persona.fecha_nombramiento > fecha for persona in regla.representantes
    ):
        raise problema(
            422, "REPRESENTACION_NO_VIGENTE", "Revisa las fechas del nombramiento."
        )
    habilitados = {
        persona.id_cliente: persona
        for persona in regla.representantes
        if persona.fin_periodo is None
        or fecha <= persona.fin_periodo
        or persona.respaldo_continuidad is not None
    }
    if not habilitados:
        raise problema(
            422,
            "JURIDICO_SIN_REPRESENTANTE",
            "Acredita al menos un representante vigente.",
        )

    firmantes: set[int] = set()
    for firma in consentimiento.firmas:
        persona = habilitados.get(firma.id_firmante)
        if (
            persona is None
            or firma.id_firmante in firmantes
            or not max(regla.fecha_efectiva, persona.fecha_nombramiento)
            <= firma.fecha_firma
            <= fecha
        ):
            raise problema(
                422,
                "FIRMA_NO_VALIDA",
                "Revisa los firmantes, sus facultades y las fechas.",
            )
        firmantes.add(firma.id_firmante)

    if set(regla.obligatorios) - firmantes:
        raise problema(
            422,
            "FIRMA_OBLIGATORIA_FALTANTE",
            "Registra las firmas de las personas obligatorias.",
        )
    if len(firmantes) < regla.minimo_firmantes:
        raise problema(
            422, "FIRMAS_INSUFICIENTES", "Completa el mínimo de firmas requerido."
        )


def guardar_representacion_inicial(
    conn: Connection,
    *,
    id_cliente: int,
    regla: ReglaRepresentacion,
    consentimiento: ConsentimientoEmpresarial,
    actor: int,
    fecha: date,
    permitir_archivos: bool = False,
) -> int:
    """Guarda la regla y las constancias en la transacción del alta."""
    validar_firmas(regla, consentimiento, fecha)
    version = insertar_version(
        conn, id_cliente, regla, actor, fecha, permitir_archivos=permitir_archivos
    )
    conn.execute(
        text("""
            INSERT Clientes.ConsentimientoEmpresarial
                (IdVersion, IdFirmante, VersionTexto, FechaFirma, TipoRespaldo, Respaldo, VerificadoPor)
            VALUES (:version, :firmante, :texto, :fecha, :tipo, :respaldo, :actor)
        """),
        [
            {
                "version": version,
                "firmante": firma.id_firmante,
                "texto": consentimiento.version_texto,
                "fecha": firma.fecha_firma,
                "tipo": firma.respaldo.tipo,
                "respaldo": firma.respaldo.referencia,
                "actor": actor,
            }
            for firma in consentimiento.firmas
        ],
    )
    return version


def insertar_version(
    conn: Connection,
    id_cliente: int,
    regla: ReglaRepresentacion,
    actor: int,
    fecha: date,
    *,
    permitir_archivos: bool = False,
) -> int:
    adjuntos = regla.adjuntos()
    if adjuntos:
        if not permitir_archivos:
            raise problema(
                422,
                "RESPALDO_INVALIDO",
                "Los archivos de una ficha existente no se pueden reutilizar para el alta.",
            )
        _validar_archivos(conn, id_cliente, adjuntos)
    for persona in sorted(
        regla.representantes, key=lambda representante: representante.id_cliente
    ):
        validar_persona_relacionada(conn, persona.id_cliente, fecha)

    version = conn.execute(
        text("""
            INSERT Clientes.RepresentacionEmpresarial
                (IdCliente, FechaInicio, MinimoFirmantes, RegistradoPor)
            OUTPUT inserted.IdVersion
            VALUES (:cliente, :inicio, :minimo, :actor)
        """),
        {
            "cliente": id_cliente,
            "inicio": regla.fecha_efectiva,
            "minimo": regla.minimo_firmantes,
            "actor": actor,
        },
    ).scalar_one()
    obligatorios = set(regla.obligatorios)
    conn.execute(
        text("""
            INSERT Clientes.RepresentanteEmpresarial
                (IdVersion, IdRepresentante, Cargo, Obligatorio, FechaNombramiento,
                 FinPeriodo, TipoRespaldo, Respaldo, TipoRespaldoContinuidad, RespaldoContinuidad)
            VALUES (:version, :persona, :cargo, :obligatorio, :nombramiento,
                    :fin, :tipo, :respaldo, :tipo_continuidad, :continuidad)
        """),
        [
            {
                "version": version,
                "persona": persona.id_cliente,
                "cargo": persona.cargo,
                "obligatorio": persona.id_cliente in obligatorios,
                "nombramiento": persona.fecha_nombramiento,
                "fin": persona.fin_periodo,
                "tipo": persona.respaldo.tipo,
                "respaldo": persona.respaldo.referencia,
                "tipo_continuidad": continuidad.tipo if continuidad else None,
                "continuidad": continuidad.referencia if continuidad else None,
            }
            for persona in regla.representantes
            for continuidad in (persona.respaldo_continuidad,)
        ],
    )
    if adjuntos:
        conn.execute(
            text("""
                UPDATE Clientes.RepresentanteEmpresarial
                SET IdArchivoSoporte=:soporte, IdArchivoContinuidad=:continuidad
                WHERE IdVersion=:version AND IdRepresentante=:persona
            """),
            [
                {
                    "soporte": persona.id_archivo_soporte,
                    "continuidad": persona.id_archivo_continuidad,
                    "version": version,
                    "persona": persona.id_cliente,
                }
                for persona in regla.representantes
                if persona.id_archivo_soporte is not None
                or persona.id_archivo_continuidad is not None
            ],
        )
    return int(version)


def _validar_archivos(conn: Connection, id_cliente: int, archivos: set[int]) -> None:
    if not conn.execute(
        text("""
            SELECT CASE WHEN COL_LENGTH('Clientes.RepresentanteEmpresarial','IdArchivoSoporte') IS NOT NULL
              AND COL_LENGTH('Clientes.RepresentanteEmpresarial','IdArchivoContinuidad') IS NOT NULL
              THEN 1 ELSE 0 END
        """)
    ).scalar_one():
        raise problema(
            503,
            "EVIDENCIA_NO_DISPONIBLE",
            "El respaldo digital de representantes requiere la migración de archivos.",
        )
    for archivo in sorted(archivos):
        existe = conn.execute(
            text("""
                SELECT 1 FROM Clientes.ClienteArchivo WITH (HOLDLOCK)
                WHERE IdCliente=:cliente AND IdArchivo=:archivo
                  AND EstadoAnalisis='Limpio' AND ClaseDocumento='NOMBRAMIENTO'
            """),
            {"cliente": id_cliente, "archivo": archivo},
        ).scalar_one_or_none()
        if existe is None:
            raise problema(
                422,
                "RESPALDO_INVALIDO",
                "Selecciona un nombramiento limpio de esta ficha.",
            )


def cambiar_version(
    conn: Connection,
    id_cliente: int,
    agencia: str | None,
    cambio: CambioRepresentacion,
    actor: int,
    fecha: date,
) -> int:
    ficha = conn.execute(
        text("""
        SELECT 1 FROM Clientes.Cliente WITH (UPDLOCK,HOLDLOCK)
        WHERE IdCliente=:cliente AND TipoCliente='Juridico' AND Estado<>'Eliminado'
          AND (CAST(:agencia AS char(3)) IS NULL OR IdAgenciaRegistro=:agencia)
    """),
        {"cliente": id_cliente, "agencia": agencia},
    ).scalar_one_or_none()
    if ficha is None:
        raise problema(
            404, "CLIENTE_NO_ENCONTRADO", "No se encontró la ficha empresarial."
        )
    actual = conn.execute(
        text("""
        SELECT IdVersion, FechaInicio
        FROM Clientes.RepresentacionEmpresarial WITH (UPDLOCK,HOLDLOCK)
        WHERE IdCliente=:cliente AND FechaFin IS NULL
    """),
        {"cliente": id_cliente},
    ).first()
    if actual is None or actual.IdVersion != cambio.id_version_anterior:
        raise problema(
            409, "REPRESENTACION_CAMBIO", "Consulta de nuevo la representación vigente."
        )
    habilitados = {
        persona.id_cliente
        for persona in cambio.representantes
        if persona.fecha_nombramiento <= cambio.fecha_efectiva
        and (
            persona.fin_periodo is None
            or persona.fin_periodo >= fecha
            or persona.respaldo_continuidad
        )
    }
    if (
        not actual.FechaInicio < cambio.fecha_efectiva <= fecha
        or len(habilitados) < cambio.minimo_firmantes
        or not set(cambio.obligatorios) <= habilitados
    ):
        raise problema(
            422,
            "REPRESENTACION_NO_VIGENTE",
            "Revisa la fecha efectiva y las facultades de la nueva regla.",
        )
    conn.execute(
        text("""
        UPDATE Clientes.RepresentacionEmpresarial SET FechaFin=:fin
        WHERE IdVersion=:version
    """),
        {"fin": cambio.fecha_efectiva - timedelta(days=1), "version": actual.IdVersion},
    )
    return insertar_version(
        conn, id_cliente, cambio, actor, fecha, permitir_archivos=True
    )


def regla_empresarial_vigente(
    conn: Connection, id_cliente: int, fecha: date
) -> tuple[int, int] | None:
    fila = conn.execute(
        text("""
        SELECT IdVersion, MinimoFirmantes FROM Clientes.RepresentacionEmpresarial WITH (HOLDLOCK)
        WHERE IdCliente=:cliente AND FechaInicio<=:fecha
          AND (FechaFin IS NULL OR FechaFin>=:fecha)
    """),
        {"cliente": id_cliente, "fecha": fecha},
    ).one_or_none()
    return (int(fila.IdVersion), int(fila.MinimoFirmantes)) if fila else None


def verificar_apertura_empresarial(
    conn: Connection, id_cliente: int, fecha: date
) -> int | None:
    """La representación para el alta no acredita firmas de una apertura de cuenta."""
    regla = regla_empresarial_vigente(conn, id_cliente, fecha)
    if regla is None:
        return None
    version, minimo = regla
    if minimo > 1:
        raise problema(
            422,
            "APERTURA_FIRMA_CONJUNTA_NO_VERIFICABLE",
            "La apertura requiere verificar firmas conjuntas para esta solicitud.",
        )
    return version


def validar_firmante_apertura(
    conn: Connection, version: int, firmante: int, fecha: date
) -> None:
    autorizado = conn.execute(
        text("""
            SELECT 1 FROM Clientes.RepresentanteEmpresarial WITH (HOLDLOCK)
            WHERE IdVersion=:version AND IdRepresentante=:persona
              AND FechaNombramiento<=:fecha
              AND (FinPeriodo IS NULL OR FinPeriodo>=:fecha OR RespaldoContinuidad IS NOT NULL)
              AND (Obligatorio=1 OR NOT EXISTS (
                  SELECT 1 FROM Clientes.RepresentanteEmpresarial WITH (HOLDLOCK)
                  WHERE IdVersion=:version AND Obligatorio=1
              ))
        """),
        {"version": version, "persona": firmante, "fecha": fecha},
    ).scalar_one_or_none()
    if autorizado is None:
        raise problema(
            422,
            "REPRESENTANTE_NO_VERIFICABLE",
            "El firmante no satisface la regla vigente.",
        )
    validar_persona_relacionada(conn, firmante, fecha)
