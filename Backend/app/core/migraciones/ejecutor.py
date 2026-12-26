"""Ejecutor de migraciones con bitácora (E0-01). **Apagado por defecto.**

Reglas:
- Solo con el login administrativo (cadena `MIGRACIONES_ODBC_<BASE>`); con el login de
  la aplicación se niega (ASVS 13.3.1, 15.2.3).
- `aplicar` requiere `MIGRACIONES_HABILITADAS=true`; `estado` solo lee.
- Antes de aplicar nada compara la suma SHA-256 de cada migración ya aplicada: si un
  archivo cambió, se detiene y nombra el archivo (PCI E-207 a E-211).
- Cada archivo va en una transacción con su registro en la bitácora: si falla, se
  revierte completo y no queda registrado. Repetir sin archivos nuevos no cambia nada.
- Fija `SESSION_CONTEXT('migration_database')` = la base verificada, que las migraciones
  exigen antes de tocar nada.
- Fija `SESSION_CONTEXT('IdEntidad')`. Con más de una entidad activa solo aplica si cada
  pendiente declara cómo recorrerlas con una línea propia:
  `-- multientidad: una-vez` (estructura o tablas comunes) o
  `-- multientidad: por-entidad` (se repite para cada entidad, en la misma transacción).
- `registrar` anota como aplicadas, sin ejecutarlas, solo las migraciones de una lista.
"""

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from app.core.migraciones.archivos import LINEA_BASE, Migracion, lotes

BITACORA_SQL = """
IF SCHEMA_ID('Migracion') IS NULL EXEC ('CREATE SCHEMA Migracion');
IF OBJECT_ID('Migracion.Bitacora', 'U') IS NULL
CREATE TABLE Migracion.Bitacora (
    IdMigracion     int IDENTITY(1,1) NOT NULL CONSTRAINT PK_MigracionBitacora PRIMARY KEY,
    Archivo         varchar(200)  NOT NULL CONSTRAINT UQ_MigracionBitacora_Archivo UNIQUE,
    SumaSha256      binary(32)    NOT NULL,
    AplicadaUTC     datetime2     NOT NULL CONSTRAINT DF_MigracionBitacora_Fecha DEFAULT (SYSUTCDATETIME()),
    AplicadaPor     sysname       NOT NULL CONSTRAINT DF_MigracionBitacora_Por DEFAULT (ORIGINAL_LOGIN()),
    DuracionMs      int           NOT NULL,
    EsLineaBase     bit           NOT NULL CONSTRAINT DF_MigracionBitacora_Base DEFAULT (0),
    VersionProducto varchar(20)   NULL
);
"""

# Grupo multientidad de la bitácora (no lleva IdEntidad). Repetible
CLASIFICAR_SQL = """
IF NOT EXISTS (SELECT 1 FROM sys.extended_properties WHERE class = 1 AND minor_id = 0
    AND name = N'multientidad' AND major_id = OBJECT_ID(N'Migracion.Bitacora'))
BEGIN
    DECLARE @g nvarchar(40) = N'T' + NCHAR(233) + N'cnica';
    EXEC sys.sp_addextendedproperty @name = N'multientidad', @value = @g,
        @level0type = N'SCHEMA', @level0name = N'Migracion',
        @level1type = N'TABLE', @level1name = N'Bitacora';
END;
"""

_RECORRIDO = re.compile(
    r"^[ \t]*--[ \t]*multientidad:[ \t]*(una-vez|por-entidad)[ \t]*$", re.MULTILINE
)
_PRINCIPAL = 1
# Marca de VersionProducto de lo registrado sin ejecutar
SIN_EJECUTAR = "sin-ejecutar"


class Sql(Protocol):
    """Lo mínimo que el ejecutor necesita de una conexión (real o de prueba)."""

    def valor(self, sql: str, **params: object) -> object: ...
    def filas(self, sql: str, **params: object) -> list[tuple]: ...
    def ejecutar(self, sql: str, **params: object) -> None: ...
    def confirmar(self) -> None: ...
    def revertir(self) -> None: ...


class MigracionRechazada(RuntimeError):
    """El ejecutor se niega a correr (login, flag, base equivocada, archivo alterado)."""


def entidades_activas(registro: Sql, nombre_base: str) -> list[int]:
    """Entidades activas según el registro de SeguridadDB. Antes de la migración que lo
    crea solo existe la 1; cualquier otro fallo se propaga."""
    base = str(registro.valor("SELECT DB_NAME()"))
    if base != nombre_base:
        raise MigracionRechazada(
            f"el registro de entidades apunta a {base}, se esperaba {nombre_base}"
        )
    if not registro.valor("SELECT COL_LENGTH('Organizacion.Entidad', 'Estado')"):
        return [_PRINCIPAL]
    filas = registro.filas(
        "SELECT IdEntidad FROM Organizacion.Entidad WHERE Estado = 'A' ORDER BY IdEntidad"
    )
    return [int(f[0]) for f in filas] or [_PRINCIPAL]


@dataclass
class Estado:
    base: str
    bitacora_instalada: bool
    aplicadas: list[str] = field(default_factory=list)
    pendientes: list[str] = field(default_factory=list)
    alteradas: list[str] = field(default_factory=list)
    desconocidas: list[str] = field(
        default_factory=list
    )  # en la bitácora pero sin archivo


class Ejecutor:
    def __init__(
        self,
        sql: Sql,
        *,
        base: str,
        nombre_base: str,
        login_aplicacion: str,
        migraciones: list[Migracion],
        habilitado: bool,
        version: str | None = None,
        entidades: Callable[[], list[int]] = lambda: [_PRINCIPAL],
    ) -> None:
        self._sql = sql
        self._base = base
        self._nombre_base = nombre_base
        self._login_app = login_aplicacion.strip().lower()
        self._migraciones = migraciones
        self._habilitado = habilitado
        self._version = version
        self._entidades = entidades

    # --- verificaciones ---------------------------------------------------------
    def _verificar_conexion(self) -> None:
        base = str(self._sql.valor("SELECT DB_NAME()"))
        if base != self._nombre_base:
            raise MigracionRechazada(
                f"la conexión apunta a {base}, se esperaba {self._nombre_base}"
            )
        login = str(self._sql.valor("SELECT ORIGINAL_LOGIN()")).strip().lower()
        if self._login_app and login == self._login_app:
            raise MigracionRechazada(
                "las migraciones no corren con el login de la aplicación; use el login administrativo"
            )

    def _bitacora(self) -> dict[str, bytes] | None:
        if not self._sql.valor("SELECT OBJECT_ID('Migracion.Bitacora', 'U')"):
            return None
        return {
            str(archivo): bytes(suma)
            for archivo, suma in self._sql.filas(
                "SELECT Archivo, SumaSha256 FROM Migracion.Bitacora"
            )
        }

    def estado(self) -> Estado:
        self._verificar_conexion()
        registradas = self._bitacora()
        estado = Estado(self._base, registradas is not None)
        registradas = registradas or {}
        archivos = {m.archivo for m in self._migraciones}
        for m in self._migraciones:
            if m.archivo not in registradas:
                estado.pendientes.append(m.archivo)
            elif registradas[m.archivo] != m.sha256:
                estado.alteradas.append(m.archivo)
            else:
                estado.aplicadas.append(m.archivo)
        estado.desconocidas = sorted(set(registradas) - archivos)
        return estado

    # --- aplicar ----------------------------------------------------------------
    def _registrar(
        self, m: Migracion, duracion_ms: int, version: str | None = None
    ) -> None:
        self._sql.ejecutar(
            "INSERT INTO Migracion.Bitacora (Archivo, SumaSha256, DuracionMs, EsLineaBase, VersionProducto) "
            "VALUES (:archivo, :suma, :ms, :base, :version)",
            archivo=m.archivo,
            suma=m.sha256,
            ms=duracion_ms,
            base=1 if m.es_linea_base else 0,
            version=version or self._version,
        )

    def _preparar(self) -> Estado:
        """Comprobaciones comunes antes de escribir."""
        if not self._habilitado:
            raise MigracionRechazada(
                "el ejecutor está apagado (MIGRACIONES_HABILITADAS=false)"
            )
        estado = self.estado()
        if estado.alteradas:
            raise MigracionRechazada(
                "migraciones aplicadas cuyo archivo cambió (suma SHA-256 distinta): "
                + ", ".join(estado.alteradas)
                + ". Una migración aplicada no se edita: la corrección es una migración nueva."
            )
        return estado

    def _instalar_bitacora(self, instalada: bool) -> None:
        if not instalada:
            self._sql.ejecutar(BITACORA_SQL)
            if self._login_app:
                # Solo el login administrativo escribe la bitácora. A dbo no se le puede negar
                self._sql.ejecutar(
                    "DECLARE @u sysname = (SELECT TOP (1) name FROM sys.database_principals "
                    "WHERE sid = SUSER_SID(:login) OR name = :login); "
                    "IF @u IS NOT NULL AND @u <> N'dbo' "
                    "EXEC ('DENY INSERT, UPDATE, DELETE ON Migracion.Bitacora TO ' + QUOTENAME(@u));",
                    login=self._login_app,
                )
        self._sql.ejecutar(CLASIFICAR_SQL)
        self._sql.confirmar()

    def _destinos(self, pendientes: list[Migracion]) -> dict[str, list[int]]:
        """En qué entidades corre cada pendiente. Valida todas antes de ejecutar ninguna."""
        if not pendientes:
            return {}
        activas = self._entidades()
        destinos: dict[str, list[int]] = {}
        sin_declarar = []
        for m in pendientes:
            marca = _RECORRIDO.search(m.contenido)
            if marca and marca[1] == "por-entidad":
                destinos[m.archivo] = activas
            elif len(activas) == 1:
                destinos[m.archivo] = activas
            else:
                destinos[m.archivo] = [_PRINCIPAL]
                if not marca:
                    sin_declarar.append(m.archivo)
        if sin_declarar:
            raise MigracionRechazada(
                "hay más de una entidad activa y estas migraciones no declaran cómo "
                "recorrerlas (-- multientidad: una-vez | por-entidad): "
                + ", ".join(sin_declarar)
            )
        return destinos

    def aplicar(self, *, marcar_linea_base: bool = False) -> list[str]:
        """Aplica las pendientes en orden y devuelve sus nombres. Con
        `marcar_linea_base` la migración cero se registra sin ejecutarla (la base
        compartida ya tiene esa estructura)."""
        estado = self._preparar()
        pendientes = [m for m in self._migraciones if m.archivo in estado.pendientes]
        destinos = self._destinos(
            [m for m in pendientes if not (m.es_linea_base and marcar_linea_base)]
        )
        self._instalar_bitacora(estado.bitacora_instalada)
        aplicadas: list[str] = []
        for m in pendientes:
            inicio = time.perf_counter()
            try:
                if m.es_linea_base and marcar_linea_base:
                    self._registrar(m, 0)
                else:
                    self._sql.ejecutar(
                        "EXEC sys.sp_set_session_context @key = N'migration_database', @value = :base",
                        base=self._nombre_base,
                    )
                    for id_entidad in destinos[m.archivo]:
                        self._sql.ejecutar(
                            "DECLARE @e smallint = :entidad; "
                            "EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = @e",
                            entidad=id_entidad,
                        )
                        for lote in lotes(m.contenido):
                            self._sql.ejecutar(lote)
                    self._registrar(m, int((time.perf_counter() - inicio) * 1000))
                self._sql.confirmar()
            except Exception:
                self._sql.revertir()
                raise
            aplicadas.append(m.archivo)
        return aplicadas

    def registrar(self, archivos: list[str]) -> list[str]:
        """Anota como aplicadas, sin ejecutarlas, exactamente las de la lista (para una
        base migrada a mano). Un solo nombre que no corresponda rechaza todo."""
        estado = self._preparar()
        repetidos = sorted({a for a in archivos if archivos.count(a) > 1})
        sobran = sorted(set(archivos) - set(estado.pendientes))
        if not archivos or repetidos or sobran:
            raise MigracionRechazada(
                "lista vacía, o con nombres repetidos, desconocidos o ya registrados: "
                + ", ".join(repetidos + sobran)
            )
        self._instalar_bitacora(estado.bitacora_instalada)
        elegidas = [m for m in self._migraciones if m.archivo in archivos]
        try:
            for m in elegidas:
                self._registrar(m, 0, SIN_EJECUTAR)
            self._sql.confirmar()
        except Exception:
            self._sql.revertir()
            raise
        return [m.archivo for m in elegidas]
