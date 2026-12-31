"""Quién puede aprobar una operación de crédito (BPM-I01.1 y BPM-I01.2).

`exigir` calcula en el servidor, con la configuración vigente, el nivel, las firmas y el
órgano que pide la operación, y por qué. Cada criterio solo puede subir la exigencia: gana
siempre lo más alto. `aprobador` da el nivel propio de quien decide.

Configuración versionada (Credito.Configuracion):
- `niveles`: bandas por monto, del tipo de crédito o, si no tiene, las generales.
- `escalamientos`: nivel, firmas y ponderación mínimos por criterio.
- `aprobadores`: nivel, ponderación, órgano y tope de cada persona. Sin ella rige el
  nivel del rol y cada firma pondera 1.
"""

import json
from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import Connection, bindparam, text

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.modules.creditos import configuracion
from app.modules.creditos.configuracion_schemas import (
    Aprobador,
    Criterio,
    Escalamiento,
    Organo,
)
from app.modules.parametros import general

Operacion = Literal[
    "OTORGAMIENTO", "NOVACION", "REFINANCIAMIENTO", "REESTRUCTURACION", "CONTINGENTE"
]
Motivo = Literal[
    "MONTO",
    "SOBRE_LIMITE_ADMINISTRACION",
    "RIESGO_ALTO",
    "RIESGO_MEDIO",
    "RIESGO_SIN_EVALUAR",
    "PEP",
    "SIN_GARANTIA",
    "OFICINA",
    "SUJETO_CUPO",
    "VINCULADO",
    "NOVACION",
    "REFINANCIAMIENTO",
    "REESTRUCTURACION",
    "ORIGINAL_CONSEJO",
]
CONSEJO: Organo = "ConsejoAdministracion"
GERENCIA: Organo = "Gerencia"
# Estas operaciones van al Consejo aunque nadie haya configurado su escalamiento
_SIEMPRE_CONSEJO: frozenset[Criterio] = frozenset({"SUJETO_CUPO", "VINCULADO"})


@dataclass(frozen=True)
class Exigencia:
    nivel: int
    votos: int
    # Cualquiera de estos; vacío: basta el nivel
    organos: tuple[Organo, ...] = ()
    motivos: tuple[Motivo, ...] = ("MONTO",)
    ponderacion_minima: int = 1

    @property
    def ponderacion(self) -> int:
        """Cada firma pondera al menos 1: nunca se pide menos que las firmas."""
        return max(self.votos, self.ponderacion_minima)

    def completa(self, ponderaciones: Collection[int]) -> bool:
        """Personas distintas y suma suficiente: una ponderación alta no reemplaza a
        otra firma. Recibe la ponderación de cada voto válido."""
        return (
            len(ponderaciones) >= self.votos and sum(ponderaciones) >= self.ponderacion
        )

    def constancia(self) -> str:
        """La instantánea que se guarda con el voto."""
        return json.dumps(
            {
                "nivel": self.nivel,
                "votos": self.votos,
                "ponderacion": self.ponderacion,
                "organos": self.organos,
                "motivos": self.motivos,
            }
        )

    def cumple(self, nivel: int, organo: str | None) -> bool:
        return nivel >= self.nivel and (not self.organos or organo in self.organos)


@dataclass(frozen=True)
class Quien:
    nivel: int
    organo: Organo | None = None
    monto_maximo: Decimal | None = None
    ponderacion: int = 1


@dataclass(frozen=True)
class Original:
    """La instancia que aprobó el crédito que ahora se modifica."""

    nivel: int = 0
    consejo: bool = False


_NIVELES = text("""
    SELECT r.Desde,r.Hasta,r.Nivel,r.Votos,r.Ponderacion
    FROM Credito.fn_ConfiguracionVigente('niveles', :tipo, :fecha) cfg
    CROSS APPLY OPENJSON(cfg.Filas) WITH (
      Desde decimal(18,2) '$.montoDesde', Hasta decimal(18,2) '$.montoHasta',
      Nivel int '$.nivelJerarquiaMinimo', Votos int '$.aprobacionesRequeridas',
      Ponderacion int '$.ponderacionRequerida'
    ) r
""")
# Una relación terminada después de pedir el crédito sigue contando. Vale en ambos
# sentidos: la ficha pudo declararla en cualquiera de las dos personas.
_CONTEXTO = text("""
    SELECT s.IdTipoCredito, c.Identificacion,
      CASE WHEN g.Garantes>0 THEN 1 ELSE 0 END AS Garantizada,
      r.NivelRiesgoLAFT, r.EsPEP, v.SujetoCupo, v.Vinculado
    FROM Credito.CreditoSolicitud s
    JOIN Clientes.Cliente c ON c.IdCliente=s.IdCliente
    CROSS APPLY (
      SELECT COUNT(*) AS Garantes FROM Credito.Garante gar
      WHERE gar.IdGarante=s.IdGarante OR EXISTS (
        SELECT 1 FROM Credito.CreditoGarante cg
        WHERE cg.IdSolicitud=s.IdSolicitud AND cg.IdGarante=gar.IdGarante
          AND cg.Estado='Activo')
    ) g
    OUTER APPLY (
      SELECT TOP (1) rc.NivelRiesgoLAFT, rc.EsPEP FROM Clientes.RiesgoCliente rc
      WHERE rc.IdCliente=s.IdCliente AND rc.EsVigente=1
        AND (rc.VigenteHasta IS NULL OR rc.VigenteHasta>=:fecha)
      ORDER BY rc.IdEvaluacion DESC
    ) r
    CROSS APPLY (
      SELECT COALESCE(MAX(CASE WHEN rel.TipoRelacion='SujetoCupo' THEN 1 END),0) AS SujetoCupo,
             COALESCE(MAX(CASE WHEN rel.TipoRelacion='Vinculado' THEN 1 END),0) AS Vinculado
      FROM Clientes.ClienteRelacion rel
      WHERE s.IdCliente IN (rel.IdCliente,rel.IdClienteRelacionado)
        AND rel.TipoRelacion IN ('SujetoCupo','Vinculado')
        AND rel.FechaInicio<=:fecha
        AND (rel.FechaFin IS NULL OR rel.FechaFin>=CAST(s.FechaSolicitud AS date))
    ) v
    WHERE s.IdSolicitud=:solicitud
""")
_CONYUGES = text("""
    SELECT c.Identificacion
    FROM Credito.CreditoSolicitud s
    JOIN Clientes.ClienteRelacion rel ON s.IdCliente IN (rel.IdCliente,rel.IdClienteRelacionado)
      AND rel.TipoRelacion='Conyuge' AND rel.FechaInicio<=:fecha
      AND (rel.FechaFin IS NULL OR rel.FechaFin>=CAST(s.FechaSolicitud AS date))
    JOIN Clientes.Cliente c ON c.IdCliente IN (rel.IdCliente,rel.IdClienteRelacionado)
      AND c.IdCliente<>s.IdCliente
    WHERE s.IdSolicitud=:solicitud
""")
_ORIGINAL = text("""
    SELECT COALESCE(MAX(NivelJerarquia),0) AS Nivel,
      COALESCE(MAX(CASE WHEN Organo='ConsejoAdministracion' THEN 1 END),0) AS Consejo
    FROM Credito.CreditoAprobacion
    WHERE IdSolicitud=:solicitud AND Decision='APROBAR'
""")
_CEDULAS = text("""
    SELECT 1 FROM Organizacion.Usuarios
    WHERE UsuarioID IN :usuarios AND LTRIM(RTRIM(Cedula)) IN :documentos
""").bindparams(
    bindparam("usuarios", expanding=True), bindparam("documentos", expanding=True)
)


def _banda(
    conn: Connection, monto: Decimal, fecha: date, agencia: str, tipo: int
) -> Exigencia:
    filas = conn.execute(_NIVELES, {"fecha": fecha, "tipo": tipo}).mappings().all()
    aplican = [
        fila
        for fila in filas
        if fila["Desde"] <= monto and (fila["Hasta"] is None or monto <= fila["Hasta"])
    ]
    if len(aplican) == 1 and aplican[0]["Nivel"] and aplican[0]["Votos"]:
        return Exigencia(
            int(aplican[0]["Nivel"]),
            int(aplican[0]["Votos"]),
            ponderacion_minima=int(aplican[0]["Ponderacion"] or 1),
        )
    if (
        not aplican
        and filas
        and all(fila["Hasta"] is not None and monto > fila["Hasta"] for fila in filas)
    ):
        try:
            votos = general.valor(conn, "CRE_APROBACIONES_SOBRE_MAXIMO", fecha, agencia)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        else:
            if type(votos) is int and 2 <= votos <= 255:
                return Exigencia(
                    max(int(fila["Nivel"]) for fila in filas),
                    votos,
                    (CONSEJO,),
                    ("MONTO", "SOBRE_LIMITE_ADMINISTRACION"),
                    max(int(fila["Ponderacion"] or 1) for fila in filas),
                )
    raise problema(
        503,
        "POLITICA_APROBACION_NO_DISPONIBLE",
        "No hay politica vigente para el monto.",
    )


def _restringir(
    vigentes: tuple[Organo, ...], nuevos: tuple[Organo, ...]
) -> tuple[Organo, ...]:
    """El Consejo está en todas las listas, así que la intersección nunca queda vacía."""
    return tuple(o for o in nuevos if o in vigentes) if vigentes else nuevos


def resolver(
    conn: Connection,
    *,
    monto: Decimal,
    fecha: date,
    agencia: str,
    tipo: int,
    criterios: Iterable[Criterio] = (),
    riesgo_sin_evaluar: bool = False,
    operacion: Operacion = "OTORGAMIENTO",
    original: Original | None = None,
) -> Exigencia:
    """La regla, sin mirar ninguna solicitud: la usa también el simulador.

    Un contingente sigue las mismas reglas que un otorgamiento por su monto."""
    base = _banda(conn, monto, fecha, agencia, tipo)
    nivel, votos, organos = base.nivel, base.votos, base.organos
    ponderacion = base.ponderacion_minima
    motivos: list[Motivo] = list(base.motivos)
    presentes = set(criterios)
    filas = [
        Escalamiento.model_validate(fila)
        for fila in configuracion.vigente(conn, "escalamientos", tipo, fecha) or []
    ]
    for fila in filas:
        sin_evaluar = riesgo_sin_evaluar and fila.criterio == "RIESGO_ALTO"
        if (
            not (fila.criterio in presentes or sin_evaluar)
            or (fila.id_agencia is not None and fila.id_agencia != agencia)
            or (fila.monto_desde is not None and monto < fila.monto_desde)
        ):
            continue
        nivel = max(nivel, fila.nivel_jerarquia_minimo)
        votos = max(votos, fila.aprobaciones_requeridas)
        ponderacion = max(ponderacion, fila.ponderacion_requerida or 1)
        motivos.append("RIESGO_SIN_EVALUAR" if sin_evaluar else fila.criterio)
    for criterio in sorted(presentes & _SIEMPRE_CONSEJO):
        organos = (CONSEJO,)
        motivos.append(criterio)
    original = original or Original()
    if operacion in ("REFINANCIAMIENTO", "REESTRUCTURACION"):
        organos = _restringir(organos, (CONSEJO, GERENCIA))
        motivos.append(operacion)
    elif operacion == "NOVACION":
        nivel = max(nivel, original.nivel)
        motivos.append(operacion)
    if operacion not in ("OTORGAMIENTO", "CONTINGENTE") and original.consejo:
        organos = (CONSEJO,)
        motivos.append("ORIGINAL_CONSEJO")
    return Exigencia(nivel, votos, organos, tuple(dict.fromkeys(motivos)), ponderacion)


def _es_administrador(
    conn: Connection, solicitud: int, documento: str | None, fecha: date
) -> bool:
    """El deudor o su cónyuge figura entre los aprobadores de la cooperativa."""
    usuarios = [a.id_usuario for a in _aprobadores(conn, fecha) or []]
    if not usuarios:
        return False
    parametros = {"solicitud": solicitud, "fecha": fecha}
    documentos = {
        str(d).strip()
        for d in (documento, *conn.execute(_CONYUGES, parametros).scalars())
        if d and str(d).strip()
    }
    if not documentos:
        return False
    with get_engine("seguridad").connect() as seguridad:
        return (
            seguridad.execute(
                _CEDULAS, {"usuarios": usuarios, "documentos": sorted(documentos)}
            ).first()
            is not None
        )


def exigir(
    conn: Connection,
    solicitud: int,
    monto: Decimal,
    fecha: date,
    agencia: str,
    operacion: Operacion = "OTORGAMIENTO",
) -> Exigencia:
    """Lo que pide hoy esta solicitud o la modificación de su crédito."""
    datos = (
        conn.execute(_CONTEXTO, {"solicitud": solicitud, "fecha": fecha})
        .mappings()
        .one()
    )
    criterios: set[Criterio] = {"OFICINA"}
    if not datos["Garantizada"]:
        criterios.add("SIN_GARANTIA")
    if datos["NivelRiesgoLAFT"] == "Alto":
        criterios.add("RIESGO_ALTO")
    elif datos["NivelRiesgoLAFT"] == "Medio":
        criterios.add("RIESGO_MEDIO")
    if datos["EsPEP"]:
        criterios.add("PEP")
    if datos["Vinculado"]:
        criterios.add("VINCULADO")
    if datos["SujetoCupo"] or _es_administrador(
        conn, solicitud, datos["Identificacion"], fecha
    ):
        criterios.add("SUJETO_CUPO")
    original = None
    if operacion not in ("OTORGAMIENTO", "CONTINGENTE"):
        fila = conn.execute(_ORIGINAL, {"solicitud": solicitud}).mappings().one()
        original = Original(int(fila["Nivel"]), bool(fila["Consejo"]))
    return resolver(
        conn,
        monto=monto,
        fecha=fecha,
        agencia=agencia,
        tipo=int(datos["IdTipoCredito"]),
        criterios=criterios,
        riesgo_sin_evaluar=datos["NivelRiesgoLAFT"] is None,
        operacion=operacion,
        original=original,
    )


def _aprobadores(conn: Connection, fecha: date) -> list[Aprobador] | None:
    filas = configuracion.vigente(conn, "aprobadores", 0, fecha)
    return None if filas is None else [Aprobador.model_validate(fila) for fila in filas]


def aprobador(conn: Connection, usuario: int, nivel_rol: int, fecha: date) -> Quien:
    """El nivel propio de una persona. Con aprobadores configurados, quien no figura
    no aprueba; sin configurar, vale el nivel de su rol y nadie integra un órgano."""
    configurados = _aprobadores(conn, fecha)
    if configurados is None:
        return Quien(nivel_rol)
    for fila in configurados:
        if fila.id_usuario == usuario:
            return Quien(
                fila.nivel_jerarquia, fila.organo, fila.monto_maximo, fila.ponderacion
            )
    return Quien(0)


def por_quien_decide(
    conn: Connection, actor: int, delegante: int | None, nivel_rol: int, fecha: date
) -> Quien:
    """En un encargo cuentan el nivel, el tope y la ponderación del delegante, no su órgano: el
    puesto en el Consejo o en la Gerencia no se delega."""
    if delegante is None:
        return aprobador(conn, actor, nivel_rol, fecha)
    propio = aprobador(conn, delegante, nivel_rol, fecha)
    return replace(propio, organo=None)


def nivel_visible(
    conn: Connection,
    actor: int,
    delegantes: Iterable[int],
    nivel_rol: int,
    fecha: date,
) -> int:
    """El mayor nivel con que el usuario puede decidir: filtra lo que se le muestra."""
    return max(
        aprobador(conn, usuario, nivel_rol, fecha).nivel
        for usuario in (actor, *delegantes)
    )


def comprobar(exigencia: Exigencia, quien: Quien, monto: Decimal) -> None:
    if quien.nivel < exigencia.nivel or (
        quien.monto_maximo is not None and monto > quien.monto_maximo
    ):
        raise problema(403, "NIVEL_INSUFICIENTE", "El nivel no cubre la operación.")
    if exigencia.organos and quien.organo not in exigencia.organos:
        raise problema(
            403,
            "APROBACION_ORGANO_REQUERIDA",
            "Esta operación la aprueba un órgano de gobierno de la cooperativa.",
        )
