"""Fakes y helpers compartidos para pruebas unitarias de reportes."""

from decimal import Decimal
from typing import Any

PARAMETROS_DEF_REPORTES: dict[str, dict[str, Any]] = {
    "REP_FILAS_MAX_CSV": {
        "IdParametro": 1,
        "Clave": "REP_FILAS_MAX_CSV",
        "Modulo": "Reportes",
        "TipoDato": "Entero",
        "Estado": "A",
        "ValorMinimo": Decimal(1),
        "ValorMaximo": None,
        "ValoresPermitidos": None,
    },
    "REP_FILAS_MAX_PDF": {
        "IdParametro": 2,
        "Clave": "REP_FILAS_MAX_PDF",
        "Modulo": "Reportes",
        "TipoDato": "Entero",
        "Estado": "A",
        "ValorMinimo": Decimal(1),
        "ValorMaximo": None,
        "ValoresPermitidos": None,
    },
}


class FakeRow(dict):
    """Fila que soporta acceso por clave y por atributo (como Row de SQLAlchemy)."""

    def __getattr__(self, nombre: str) -> Any:
        try:
            return self[nombre]
        except KeyError as exc:
            raise AttributeError(nombre) from exc


class FakeResult:
    """Resultado simulado compatible con la interfaz de SQLAlchemy."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = [FakeRow(r) for r in rows]

    def __iter__(self):
        return iter(self._rows)

    def mappings(self) -> "FakeResult":
        return self

    def all(self) -> list[FakeRow]:
        return list(self._rows)

    def first(self) -> FakeRow | None:
        return self._rows[0] if self._rows else None

    def one_or_none(self) -> FakeRow | None:
        if len(self._rows) > 1:
            raise AssertionError("Se esperaba una sola fila o ninguna.")
        return self._rows[0] if self._rows else None


def ejecutar_parametros(
    sql: str,
    params: dict[str, Any] | None,
    valores_param: dict[int, str],
    parametros_def: dict[str, dict[str, Any]] | None = None,
) -> FakeResult | None:
    """Resuelve consultas simuladas sobre Parametros.Parametro y ParametroValor."""
    definiciones = (
        parametros_def if parametros_def is not None else PARAMETROS_DEF_REPORTES
    )
    if "FROM Parametros.Parametro " in sql:
        clave = (params or {}).get("clave")
        defn = definiciones.get(str(clave))
        return FakeResult([defn] if defn is not None else [])
    if "FROM Parametros.ParametroValor" in sql:
        id_param = int((params or {}).get("id", 0))
        valor = valores_param.get(id_param)
        return FakeResult([{"Valor": valor}] if valor is not None else [])
    return None


class FakeCoopConn:
    """Conexión simulada a CooperativaDB para definiciones y parámetros de reportes."""

    def __init__(
        self,
        filas_def: list[dict[str, Any]],
        valores_param: dict[int, str] | None = None,
        parametros_def: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self._filas_def = filas_def
        self._valores = {
            1: "50000",
            2: "2000",
            **(valores_param or {}),
        }
        self._parametros_def = parametros_def

    def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> FakeResult:
        sql = str(stmt)
        if "FROM Reportes.Definicion" in sql and "WHERE Codigo = :codigo" in sql:
            codigo = (params or {}).get("codigo")
            return FakeResult([f for f in self._filas_def if f["Codigo"] == codigo])
        if "FROM Reportes.Definicion" in sql:
            return FakeResult(list(self._filas_def))
        res_param = ejecutar_parametros(
            sql, params, self._valores, self._parametros_def
        )
        if res_param is not None:
            return res_param
        return FakeResult([])
