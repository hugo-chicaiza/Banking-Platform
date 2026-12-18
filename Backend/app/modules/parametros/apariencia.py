"""Color institucional personalizable (`APARIENCIA_COLOR_TEMA`).

Se modela como un parámetro institucional en `Parametros.Parametro` (global, no sensible,
tipo Texto validado como `#RRGGBB`, valor por defecto `#660C6B`).
"""

import re
from datetime import date
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import Connection, text

CLAVE = "APARIENCIA_COLOR_TEMA"
COLOR_DEFECTO = "#660C6B"
_HEX = re.compile(r"#[0-9A-Fa-f]{6}", re.ASCII)


def leer(valor: object) -> str:
    """Valida que el color tenga formato hexadecimal `#RRGGBB`."""
    if not isinstance(valor, str) or _HEX.fullmatch(valor) is None:
        raise ValueError("El color debe tener formato hexadecimal #RRGGBB.")
    return valor


def validar(clave: str, valor: object) -> None:
    """Valida el formato `#RRGGBB` cuando la clave corresponde al color del tema."""
    if clave == CLAVE:
        leer(valor)


def color_vigente(
    conn: Connection, fecha: date
) -> tuple[str, Literal["PARAMETRO", "DEFECTO"]]:
    """Devuelve el color vigente en `fecha` o el morado institucional por defecto."""
    from app.modules.parametros import general

    try:
        valor = general.valor(conn, CLAVE, fecha)
    except HTTPException as error:
        if error.status_code == 404:
            return COLOR_DEFECTO, "DEFECTO"
        raise
    return leer(valor), "PARAMETRO"


def preparar_reemplazo_mismo_dia(
    conn: Connection, clave: str, desde: date
) -> None:
    """Permite actualizar el color varias veces en el mismo día sin romper la cadena."""
    if clave != CLAVE:
        return
    id_parametro = conn.execute(
        text("SELECT IdParametro FROM Parametros.Parametro WHERE Clave = :clave"),
        {"clave": clave},
    ).scalar()
    if id_parametro is None:
        return
    posterior = conn.execute(
        text("""
            SELECT 1 FROM Parametros.ParametroValor
            WHERE IdParametro = :id AND IdAgencia IS NULL AND Estado = 'A'
              AND VigenciaDesde > :desde
        """),
        {"id": id_parametro, "desde": desde},
    ).scalar()
    if posterior is not None:
        return
    actual = (
        conn.execute(
            text("""
                SELECT IdParametroValor, IdValorAnterior, VigenciaHastaAnterior
                FROM Parametros.ParametroValor
                WHERE IdParametro = :id AND IdAgencia IS NULL AND Estado = 'A'
                  AND VigenciaDesde = :desde
            """),
            {"id": id_parametro, "desde": desde},
        )
        .mappings()
        .first()
    )
    if actual is None:
        return
    conn.execute(
        text("""
            UPDATE Parametros.ParametroValor
            SET Estado = 'C'
            WHERE IdParametroValor = :id AND Estado = 'A'
        """),
        {"id": actual["IdParametroValor"]},
    )
    if actual["IdValorAnterior"] is not None:
        conn.execute(
            text("""
                UPDATE Parametros.ParametroValor
                SET VigenciaHasta = :hasta
                WHERE IdParametroValor = :id AND Estado = 'A'
            """),
            {
                "id": actual["IdValorAnterior"],
                "hasta": actual["VigenciaHastaAnterior"],
            },
        )
