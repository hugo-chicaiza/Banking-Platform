"""Persistencia de valores de campos adicionales de la entidad."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

from pydantic import ConfigDict, Field
from sqlalchemy import Connection, RowMapping, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.parametros.campos_adicionales import (
    Campo,
    Entrada,
    Tipo,
    validar_guardado,
    valores_visibles,
)


class CamposEntrada(CamelModel):
    model_config = ConfigDict(extra="forbid")
    valores: dict[str, Entrada] = Field(max_length=100)


class CampoVista(CamelModel):
    clave: str
    etiqueta: str
    tipo: Tipo
    editable: bool
    obligatorio: bool
    valor: str | None


_DISPONIBLE = text("SELECT OBJECT_ID(N'Parametros.CampoAdicional',N'U')")

_CAMPOS = text("""
    SELECT c.IdCampo, c.Clave, c.Etiqueta, c.Tipo, c.Obligatorio,
           c.LongitudMaxima, c.Minimo, c.Maximo, r.Rol, r.PuedeEditar, v.Valor
    FROM Parametros.CampoAdicional c
    JOIN Parametros.CampoRol r ON r.IdEntidad=c.IdEntidad AND r.IdCampo=c.IdCampo
    LEFT JOIN Parametros.CampoValor v ON v.IdEntidad=c.IdEntidad AND v.IdCampo=c.IdCampo
        AND v.ClaveRecurso=:recurso AND :leer_valores=1
    WHERE c.IdEntidad=:entidad AND c.Ambito=:ambito AND c.Activo=1
      AND (:incluir_personales=1 OR c.EsPersonal=0)
      AND (:solo_personales=0 OR c.EsPersonal=1)
      AND (:clave IS NULL OR c.Clave=:clave)
      AND (:id_campo IS NULL OR c.IdCampo=:id_campo)
    ORDER BY c.Clave,r.Rol
""")
_GUARDAR = text("""
    UPDATE Parametros.CampoValor SET Valor=:valor
    WHERE IdEntidad=:entidad AND IdCampo=:campo AND ClaveRecurso=:recurso;
    IF @@ROWCOUNT=0
        INSERT Parametros.CampoValor (IdEntidad,IdCampo,ClaveRecurso,Valor)
        VALUES (:entidad,:campo,:recurso,:valor);
""")
_BORRAR = text("""
    DELETE Parametros.CampoValor
    WHERE IdEntidad=:entidad AND IdCampo=:campo AND ClaveRecurso=:recurso
""")


@dataclass(frozen=True, slots=True)
class Vinculo:
    id_campo: int
    etiqueta: str
    regla: Campo
    valor: str | None


def exigir_esquema(conn: Connection) -> None:
    if conn.execute(_DISPONIBLE).scalar() is None:
        raise problema(
            503, "CAMPOS_NO_DISPONIBLES", "Los campos adicionales no están instalados."
        )


def cargar_campos(
    conn: Connection,
    datos: dict[str, Any],
    *,
    incluir_personales: bool = True,
    solo_personales: bool = False,
    leer_valores: bool = True,
    clave: str | None = None,
    id_campo: int | None = None,
) -> list[Vinculo]:
    grupos: dict[int, list[RowMapping]] = {}
    for fila in conn.execute(
        _CAMPOS,
        {
            **datos,
            "incluir_personales": incluir_personales,
            "solo_personales": solo_personales,
            "leer_valores": leer_valores,
            "clave": clave,
            "id_campo": id_campo,
        },
    ).mappings():
        grupos.setdefault(fila["IdCampo"], []).append(fila)
    return [_vinculo(id_, filas) for id_, filas in grupos.items()]


def _vinculo(id_campo: int, filas: Sequence[RowMapping]) -> Vinculo:
    fila = filas[0]
    regla = Campo(
        fila["Clave"],
        cast(Tipo, fila["Tipo"]),
        fila["Obligatorio"],
        frozenset(r["Rol"] for r in filas),
        frozenset(r["Rol"] for r in filas if r["PuedeEditar"]),
        fila["LongitudMaxima"],
        fila["Minimo"],
        fila["Maximo"],
    )
    return Vinculo(id_campo, fila["Etiqueta"], regla, fila["Valor"])


def presentar_campos(
    campos: list[Vinculo], roles: frozenset[str], puede_editar: bool
) -> list[CampoVista]:
    valores = valores_visibles(
        (c.regla for c in campos),
        roles,
        {c.regla.clave: c.valor for c in campos if c.valor is not None},
    )
    return [
        CampoVista(
            clave=c.regla.clave,
            etiqueta=c.etiqueta,
            tipo=c.regla.tipo,
            editable=puede_editar and c.regla.editable(roles),
            obligatorio=c.regla.obligatorio,
            valor=valores.get(c.regla.clave),
        )
        for c in campos
        if c.regla.visible(roles)
    ]


def guardar_valores(
    conn: Connection,
    datos: dict[str, Any],
    campos: list[Vinculo],
    roles: frozenset[str],
    valores: dict[str, Entrada],
) -> list[str]:
    actuales = {c.regla.clave: c.valor for c in campos if c.valor is not None}
    delta = validar_guardado(
        (c.regla for c in campos),
        roles,
        valores,
        actuales,
    )
    for campo in campos:
        clave = campo.regla.clave
        if clave not in delta or delta[clave] == campo.valor:
            continue
        valor = delta[clave]
        conn.execute(
            _BORRAR if valor is None else _GUARDAR,
            {**datos, "campo": campo.id_campo, "valor": valor},
        )
    return sorted(delta)
