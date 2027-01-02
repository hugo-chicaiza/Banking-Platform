"""Línea base de las dos bases (AIS-I02.1). SOLO contra copias `*_desechable` locales.

    python -m scripts.linea_base

Lo lanza `restaurar-bd.yml` (modo=linea-base). De cada copia restaurada: extrae la
estructura completa con sqlpackage (tablas, índices, restricciones, módulos, políticas
de filas, roles, secuencias y propiedades; sin usuarios, inicios de sesión, permisos ni
datos), genera el guion de creación, lo aplica a una base vacía y compara. Deja en
`linea_base/` un guion por base y el inventario de tablas con su grupo y motivo.
"""

import os
import re
import subprocess  # nosec B404 - docker y sqlpackage, con argumentos en lista
import sys
import tempfile
import xml.etree.ElementTree as ET  # nosec B405 - informe que genera sqlpackage
from pathlib import Path

import pyodbc

from app.core.config.settings import get_settings
from scripts.ensayo_multientidad import BASES, exigir_desechable, mensajes, resumir
from scripts.revisar_filtro_entidad import NO_PROPIAS

SALIDA = Path(__file__).resolve().parents[1] / "linea_base"
# Cuentas y permisos son de cada entorno, no de la estructura
EXCLUIR = "Users;Logins;RoleMembership;ServerRoleMembership;Permissions"
# El nombre de la base destino lo pone quien aplica el guion (-v DatabaseName=...)
_SETVAR = re.compile(r"^:setvar (DatabaseName|Default\w+) .*\r?\n", re.MULTILINE)
# Motivo de las tablas sin entidad anteriores a `NO_PROPIAS`
MOTIVOS = {
    "Caja.TipoMovimientoCaja": "Tipos usados por el código",
    "Canal.Canal": "Lista de canales del sistema",
    "Contabilidad.ElementoCUC": "Elementos del catálogo único, iguales para todas",
    "Contabilidad.RolCuentaProducto": "Roles contables definidos por el sistema",
    "Contabilidad.TiposAsiento": "Tipos usados por el código",
    "Credito.SegmentoCredito": "Segmentos del regulador",
    "Parametros.Parametro": "Definición del parámetro; el valor es por entidad",
    "ProductosFinancieros.TipoProducto": "Tipos del sistema",
    "ProductosFinancieros.TipoRestriccion": "Tipos del sistema",
    "Reportes.Definicion": "Definiciones en código",
    "Tarjeta.TransicionEstado": "Máquina de estados del sistema",
    "Transacciones.TipoTransaccion": "Códigos usados por el código",
    "Transacciones.TipoTransaccionCanal": "Matriz del sistema (revisar si una entidad puede apagar canales)",
    "Auditoria.TipoEvento": "Catálogo de eventos del código",
    "Pruebas.PanFicticio": "Solo pruebas",
    "Seguridad.E607CatalogoPropiedad": "Catálogo de la base",
    "Seguridad.SesionActividad": "Clave: huella de sesión",
    "Seguridad.SesionesATMRevocadas": "Clave: identificador de token",
    "Seguridad.SesionInvalidada": "Clave: huella de sesión",
    "Seguridad.TransaccionesInterfaz": "Catálogo de transacciones del sistema",
    "Sistema.Tarea": "Definición de tareas; la ejecución sí es por entidad",
}
_POR_ESQUEMA = {
    "catalogo": "Catálogo de referencia",
    # Retirado (202701011000); una copia que aún no lo aplicó todavía lo trae
    "e201": "Herramienta de un corte contable de una sola vez",
}
_TABLAS = (
    "SELECT s.name, t.name, CONVERT(nvarchar(40), p.value) FROM sys.tables AS t "
    "JOIN sys.schemas AS s ON s.schema_id = t.schema_id "
    "LEFT JOIN sys.extended_properties AS p ON p.class = 1 AND p.major_id = t.object_id "
    "AND p.minor_id = 0 AND p.name = N'multientidad' ORDER BY s.name, t.name"
)


class Fallo(Exception):
    """Mensaje apto para un log público."""


def guion_aplicable(texto: str) -> str:
    """Sin fijar la base ni rutas de archivos del servidor de origen."""
    return _SETVAR.sub("", texto)


def diferencias(informe: str) -> list[str]:
    """Objetos que aún haría falta cambiar, del informe de despliegue."""
    raiz = ET.fromstring(informe)  # nosec B314
    ns = {"d": raiz.tag[1 : raiz.tag.index("}")]}
    return [
        f"{operacion.get('Name')} {item.get('Type')} {item.get('Value')}"
        for operacion in raiz.iterfind(".//d:Operation", ns)
        for item in operacion.iterfind("d:Item", ns)
    ]


def inventario(tablas: dict[str, list[tuple[str, str, str | None]]]) -> str:
    motivos = {(e.lower(), t.lower()): m for (e, t), m in NO_PROPIAS.items()}
    lineas = [
        "# Inventario de tablas por base (AIS-I02.1)",
        "",
        "Generado por `scripts/linea_base.py` desde el catálogo de la copia restaurada.",
    ]
    for base, filas in tablas.items():
        lineas += ["", f"## {base} ({len(filas)} tablas)", ""]
        lineas += ["| Tabla | Grupo | Motivo |", "|---|---|---|"]
        for esquema, tabla, grupo in filas:
            if grupo == "Propia":
                motivo = "Datos de cada cooperativa"
            else:
                motivo = (
                    motivos.get((esquema.lower(), tabla.lower()))
                    or MOTIVOS.get(f"{esquema}.{tabla}")
                    or _POR_ESQUEMA.get(esquema.lower(), "")
                )
            lineas.append(
                f"| `{esquema}.{tabla}` | {grupo or 'sin grupo'} | {motivo} |"
            )
    return "\n".join(lineas) + "\n"


def _ejecutar(orden: list[str], que: str, lector=resumir) -> str:
    r = subprocess.run(  # nosec B603
        orden, capture_output=True, encoding="utf-8", errors="replace", check=False
    )
    if r.returncode:
        raise Fallo(f"{que}: salida {r.returncode}; {lector(r.stdout + r.stderr)}")
    return r.stdout


def _paquete(que: str, *argumentos: str) -> None:
    _ejecutar(["sqlpackage", *argumentos], que, mensajes)


def _cadena(base: str) -> str:
    return (
        f"Server=localhost,1433;Database={base};Encrypt=False;"
        f"TrustServerCertificate=True;User ID=sa;Password={os.environ['SQLCMDPASSWORD']}"
    )


def _odbc(base: str) -> pyodbc.Connection:
    return pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost,1433;"
        f"DATABASE={base};UID=sa;PWD={os.environ['SQLCMDPASSWORD']};"
        "Encrypt=no",
        autocommit=True,
    )


def _sqlcmd(*argumentos: str) -> None:
    contenedor = os.environ["SQL_CONTAINER"]
    _ejecutar(
        ["docker", "exec", "-e", "SQLCMDPASSWORD", contenedor]
        + ["/opt/mssql-tools18/bin/sqlcmd", "-S", "localhost", "-U", "sa", "-C"]
        + ["-b", "-I", "-f", "65001", *argumentos],
        "aplicar",
    )


def generar(base: str, origen: str, trabajo: Path) -> list[tuple[str, str, str | None]]:
    vacia = f"{base}_vacia"
    paquete = str(trabajo / f"{base}.dacpac")
    _paquete(
        f"{base}, extraer",
        "/Action:Extract",
        f"/SourceConnectionString:{_cadena(origen)}",
        f"/TargetFile:{paquete}",
    )
    with _odbc("master") as conn:
        conn.execute(
            "DECLARE @s nvarchar(300) = N'CREATE DATABASE ' + QUOTENAME(?); EXEC (@s)",
            vacia,
        )
    crudo = trabajo / f"{base}.publicar.sql"
    comunes = [f"/SourceFile:{paquete}", f"/TargetConnectionString:{_cadena(vacia)}"]
    excluir = f"/p:ExcludeObjectTypes={EXCLUIR}"
    _paquete(
        f"{base}, generar",
        "/Action:Script",
        *comunes,
        excluir,
        "/p:ScriptDatabaseOptions=False",
        f"/OutputPath:{crudo}",
    )
    guion = SALIDA / f"{base}.sql"
    # Los saltos de línea van tal cual: dentro de un módulo forman parte de su texto
    guion.write_bytes(guion_aplicable(crudo.read_bytes().decode("utf-8-sig")).encode())
    contenedor = os.environ["SQL_CONTAINER"]
    carpeta = _ejecutar(
        ["docker", "exec", contenedor, "mktemp", "-d"], "copiar"
    ).strip()
    destino = f"{carpeta}/{base}.sql"
    _ejecutar(["docker", "cp", str(guion), f"{contenedor}:{destino}"], "copiar")
    _sqlcmd("-d", "master", "-v", f"DatabaseName={vacia}", "-i", destino)
    informe = trabajo / f"{base}.informe.xml"
    _paquete(
        f"{base}, comparar",
        "/Action:DeployReport",
        *comunes,
        excluir,
        f"/OutputPath:{informe}",
    )
    if pendientes := diferencias(informe.read_text(encoding="utf-8-sig")):
        for linea in pendientes[:30]:
            print(f"  {base} difiere: {linea}")
        raise Fallo(f"{base}: la base vacía difiere en {len(pendientes)} objetos")
    with _odbc(vacia) as conn:
        filas = [(f[0], f[1], f[2]) for f in conn.execute(_TABLAS).fetchall()]
    print(f"{base}: {len(filas)} tablas, sin diferencias con la copia")
    return filas


def main() -> int:
    ajustes = get_settings()
    exigir_desechable(
        [getattr(ajustes, f"{b}_db_server") for b in BASES],
        [getattr(ajustes, f"{b}_db_name") for b in BASES],
    )
    SALIDA.mkdir(exist_ok=True)
    tablas, fallos = {}, 0
    with tempfile.TemporaryDirectory() as trabajo:
        for base in BASES:
            origen = getattr(ajustes, f"{base}_db_name")
            try:
                tablas[base] = generar(base, origen, Path(trabajo))
            except Fallo as exc:
                fallos += 1
                print(f"FALLO {exc}")
    (SALIDA / "inventario.md").write_text(inventario(tablas), encoding="utf-8")
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
