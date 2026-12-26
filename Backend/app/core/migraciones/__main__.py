"""Comando de migraciones (E0-01). **Apagado por defecto** (`MIGRACIONES_HABILITADAS=false`).

    python -m app.core.migraciones estado  --base cooperativa
    python -m app.core.migraciones aplicar --base seguridad [--marcar-linea-base]
    python -m app.core.migraciones registrar --base seguridad --lista <archivo>

`registrar` es para una base migrada a mano: anota sin ejecutar los nombres del archivo
(uno por línea, `#` comenta). `aplicar` necesita además `MIGRACIONES_ODBC_SEGURIDAD`, de
donde lee las entidades activas, también con `--base cooperativa`.

La conexión es la cadena ODBC administrativa `MIGRACIONES_ODBC_COOPERATIVA` /
`MIGRACIONES_ODBC_SEGURIDAD` (secreto aparte; nunca la de la aplicación). El ensayo en una
copia restaurada es E0-02.
"""

import argparse
import sys
from pathlib import Path

from sqlalchemy import URL, create_engine, text

from app.core.config.settings import get_settings
from app.core.migraciones.archivos import descubrir
from app.core.migraciones.ejecutor import (
    Ejecutor,
    MigracionRechazada,
    entidades_activas,
)

CARPETAS = Path(__file__).resolve().parents[3] / "migrations"


class ConexionSql:
    """Adaptador de SQLAlchemy al protocolo `Sql` del ejecutor."""

    def __init__(self, odbc: str) -> None:
        url = URL.create("mssql+pyodbc", query={"odbc_connect": odbc})
        self._conn = create_engine(url).connect()

    def valor(self, sql: str, **params: object) -> object:
        return self._conn.execute(text(sql), params).scalar()

    def filas(self, sql: str, **params: object) -> list[tuple]:
        return [tuple(f) for f in self._conn.execute(text(sql), params)]

    def ejecutar(self, sql: str, **params: object) -> None:
        if params:
            self._conn.execute(text(sql), params)
            return
        # Un lote de un archivo: tal cual, sin interpretar «:nombre» como parámetro. Se
        # recorren todos los resultados: pyodbc solo informa ahí un error posterior
        if not self._conn.in_transaction():
            self._conn.begin()
        cursor = self._conn.connection.cursor()
        try:
            cursor.execute(sql)
            while cursor.nextset():
                pass
        finally:
            cursor.close()

    def confirmar(self) -> None:
        self._conn.commit()

    def revertir(self) -> None:
        self._conn.rollback()


def _nombres(lista: str) -> list[str]:
    ruta = Path(lista).resolve()
    if not ruta.is_relative_to(Path.cwd().resolve()):
        raise MigracionRechazada("la lista debe estar dentro de la carpeta actual")
    lineas = ruta.read_text(encoding="utf-8-sig").splitlines()
    return [n for n in (x.strip() for x in lineas) if n and not n.startswith("#")]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.core.migraciones")
    ap.add_argument("accion", choices=["estado", "aplicar", "registrar"])
    ap.add_argument("--base", choices=["cooperativa", "seguridad"], required=True)
    ap.add_argument("--marcar-linea-base", action="store_true")
    ap.add_argument("--lista", help="nombres a registrar sin ejecutar")
    a = ap.parse_args(argv)
    if (a.accion == "registrar") != bool(a.lista):
        ap.error("--lista es obligatoria con registrar y solo vale ahí")
    s = get_settings()
    odbc = getattr(s, f"migraciones_odbc_{a.base}").get_secret_value()
    if not odbc:
        print(
            f"falta MIGRACIONES_ODBC_{a.base.upper()} (cadena del login administrativo)",
            file=sys.stderr,
        )
        return 2

    def entidades() -> list[int]:
        registro = s.migraciones_odbc_seguridad.get_secret_value()
        if not registro:
            raise MigracionRechazada(
                "falta MIGRACIONES_ODBC_SEGURIDAD (registro de entidades)"
            )
        return entidades_activas(ConexionSql(registro), s.seguridad_db_name)

    ejecutor = Ejecutor(
        ConexionSql(odbc),
        base=a.base,
        nombre_base=getattr(s, f"{a.base}_db_name"),
        login_aplicacion=getattr(s, f"{a.base}_db_user"),
        migraciones=descubrir(CARPETAS / a.base),
        habilitado=s.migraciones_habilitadas,
        entidades=entidades,
    )
    try:
        if a.accion == "estado":
            e = ejecutor.estado()
            print(
                f"{a.base}: bitácora {'instalada' if e.bitacora_instalada else 'sin instalar'} · "
                f"aplicadas {len(e.aplicadas)} · pendientes {len(e.pendientes)} · alteradas {len(e.alteradas)}"
            )
            for nombre in e.pendientes:
                print(f"  pendiente  {nombre}")
            for nombre in e.alteradas:
                print(f"  ALTERADA   {nombre}")
            for nombre in e.desconocidas:
                print(f"  sin archivo {nombre}")
            return 1 if e.alteradas else 0
        if a.accion == "registrar":
            for nombre in ejecutor.registrar(_nombres(a.lista)):
                print(f"registrada sin ejecutar {nombre}")
            for nombre in ejecutor.estado().pendientes:
                print(f"  sigue pendiente (aplicar la ejecutará)  {nombre}")
            return 0
        for nombre in ejecutor.aplicar(marcar_linea_base=a.marcar_linea_base):
            print(f"aplicada {nombre}")
        return 0
    except MigracionRechazada as exc:
        print(f"RECHAZADO: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
