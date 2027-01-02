"""Ensayo de las fases 3 y 4 sobre copias restauradas. SOLO contra un SQL Server local y
desechable: reescribe las bases.

Lo lanza `restaurar-bd.yml` (modo=ensayo), desde Backend: python -m scripts.ensayo_multientidad
Usa Settings (bases `*_desechable` en localhost, login administrativo) y SQL_CONTAINER, el
contenedor cuyo sqlcmd aplica los guiones como se aplican a mano. SQLCMDPASSWORD es la clave.
ENSAYO_MONGO_URI apunta a un MongoDB local y desechable, solo con documentos sintéticos.

La copia puede venir limpia (solo la fase 1) o con las migraciones y las fases 3 y 4 ya
aplicadas. Se detecta por base: la fase 4 que traiga se retira antes de empezar, las
migraciones que ya traiga no se revierten y, pase lo que pase, termina en probar_fuga.

Con las fases y las políticas puestas, y antes de revertir, ensaya la cooperativa 2 con
datos (semillas y datos sintéticos dos veces, los criterios que piden dos cooperativas,
consulta desde cada cooperativa por los
módulos de socios y bitácora, probar_fuga, exportar y restaurar solo la 2 con sus
documentos). Antes guarda las dos bases y al terminar las devuelve como estaban: las
reversiones se ensayan sobre la copia original.

Los logs del repositorio son públicos: de cada error solo sale el número, los nombres de
objetos y el paso. Nunca el texto del motor, que puede llevar valores de filas.
"""

import contextlib
import io
import logging
import os
import re
import secrets
import subprocess  # nosec B404 - docker y sqlpackage, con argumentos en lista
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pyodbc
from fastapi import HTTPException
from pydantic import ValidationError

from app.core.config.settings import get_settings
from app.core.database import entidad as entidades
from app.core.database.db import DbName, get_engine
from app.core.database.entidad import Entidad, en_entidad
from app.core.documentos import (
    DocumentoNoEncontrado,
    ErrorDocumento,
    ServicioDocumentos,
)
from app.core.documentos.almacen import AlmacenMongo
from app.core.security import audit
from app.modules.parametros import general
from app.modules.parametros.service import hoy
from app.modules.plataforma.semillas import sembrar
from scripts import (
    generar_aislamiento,
    multientidad_fase3,
    probar_fuga,
    verificar_aislamiento,
    verificar_multientidad,
)

_BACKEND = Path(__file__).resolve().parents[1]
CONFIRMAR = _BACKEND / "scripts" / "sql" / "multientidad" / "confirmar_base.sql"
BASES: tuple[DbName, ...] = ("cooperativa", "seguridad")
SUFIJO = "_desechable"
# Base de documentos del ensayo: solo lleva los sintéticos que él mismo crea
BASE_DOCUMENTOS = "ensayo" + SUFIJO
# Exacto: una lista de servidores o cualquier otro destino se rechaza
SERVIDOR_DOCUMENTOS = "localhost:27017"

MIGRACIONES: dict[str, tuple[str, ...]] = {
    "cooperativa": (
        "202612251200_multientidad_reclasificar",
        "202612251201_multientidad_default_contexto",
        "202612281000_multientidad_entidad_varias_filas",
    ),
    "seguridad": (
        "202612251201_multientidad_default_contexto",
        "202612251430_multientidad_tarea_entidad",
        "202612281100_plataforma_alta_eventos",
        "202612281200_sesion_actividad_entidad",
        "202612281201_acceso_sin_entidad",
        "202612291000_par_i06_organigrama",
        "202612291100_par_i06_eventos",
        "202612291600_admin_segundo_aprobador",
        "202612310910_gob_i01_eventos",
    ),
}

# Las posteriores a la multientidad: una copia puede traer las demás y no estas. 1 si ya
# la trae; si no, se ensaya también su reversión
YA_APLICADA = {
    "202612281000_multientidad_entidad_varias_filas": (
        "SELECT CASE WHEN EXISTS (SELECT 1 FROM sys.check_constraints "
        "WHERE name = N'CK_Entidad_UnaFila') THEN 0 ELSE 1 END"
    ),
    "202612281100_plataforma_alta_eventos": (
        "SELECT CASE WHEN EXISTS (SELECT 1 FROM Auditoria.TipoEvento "
        "WHERE CodigoEvento = 'PLATAFORMA_ENTIDAD_SEMBRADA' AND Estado = 'A') "
        "THEN 1 ELSE 0 END"
    ),
    "202612281200_sesion_actividad_entidad": (
        "SELECT CASE WHEN COL_LENGTH(N'Seguridad.SesionActividad', N'IdEntidad') "
        "IS NULL THEN 0 ELSE 1 END"
    ),
    "202612281201_acceso_sin_entidad": (
        "SELECT CASE WHEN OBJECT_ID(N'Auditoria.AccesoSinEntidad') IS NULL "
        "THEN 0 ELSE 1 END"
    ),
    "202612291000_par_i06_organigrama": (
        "SELECT CASE WHEN OBJECT_ID(N'Organizacion.Encargo') IS NULL THEN 0 ELSE 1 END"
    ),
    "202612291100_par_i06_eventos": (
        "SELECT CASE WHEN EXISTS (SELECT 1 FROM Sistema.Tarea "
        "WHERE Codigo = 'ORG_ENCARGO_FIN' AND Estado = 'A') THEN 1 ELSE 0 END"
    ),
    "202612291600_admin_segundo_aprobador": (
        "SELECT CASE WHEN EXISTS (SELECT 1 FROM Seguridad.TransaccionesInterfaz "
        "WHERE CodigoTransaccion = 'SEG-ADMIN-ROL' AND Estado = 'A') "
        "THEN 1 ELSE 0 END"
    ),
    "202612310910_gob_i01_eventos": (
        "SELECT CASE WHEN EXISTS (SELECT 1 FROM Auditoria.TipoEvento "
        "WHERE CodigoEvento = 'ORG_ORGANO_CREADO' AND Estado = 'A') "
        "THEN 1 ELSE 0 END"
    ),
}

# Se bajan y suben con la fase 4 puesta: la bajada deja la política como estaba
IDA_Y_VUELTA: tuple[tuple[DbName, str], ...] = (
    ("cooperativa", "202612291910_multientidad_politica_homologacion"),
    ("cooperativa", "202612301600_ais_i02_indices_entidad"),
)

# 1 si ningún DEFAULT de IdEntidad cae ya en la cooperativa 1
SIN_RESPALDO = (
    "SELECT CASE WHEN EXISTS (SELECT 1 FROM sys.default_constraints "
    "WHERE definition LIKE N'%isnull%session[_]context%IdEntidad%') THEN 0 ELSE 1 END"
)

# Exigen las claves de la fase 3 y la política de la fase 4: se ensayan con ellas puestas.
# Cada una con la consulta que dice (1) si la copia ya la trae, y entonces no se revierte
POSTERIORES: tuple[tuple[DbName, str, str], ...] = (
    (
        "cooperativa",
        "202612291200_par_i01_oficinas",
        (
            "SELECT CASE WHEN OBJECT_ID(N'Organizacion.ActividadOficina') IS NULL "
            "THEN 0 ELSE 1 END"
        ),
    ),
    (
        "cooperativa",
        "202612291400_par_i06_voto_delegado",
        (
            "SELECT CASE WHEN COL_LENGTH(N'Credito.CreditoAprobacion', N'IdDelegante') "
            "IS NULL THEN 0 ELSE 1 END"
        ),
    ),
    (
        "cooperativa",
        "202612291500_par_i01_autorizaciones",
        (
            "SELECT CASE WHEN OBJECT_ID(N'Organizacion.AutorizacionOperacion') IS NULL "
            "THEN 0 ELSE 1 END"
        ),
    ),
    (
        "cooperativa",
        "202612301700_ais_i04_default_sin_respaldo",
        SIN_RESPALDO,
    ),
    (
        "seguridad",
        "202612301700_ais_i04_default_sin_respaldo",
        SIN_RESPALDO,
    ),
    (
        "cooperativa",
        "202612302000_par_i08_lotes",
        "SELECT CASE WHEN OBJECT_ID(N'Sistema.Lote') IS NULL THEN 0 ELSE 1 END",
    ),
    (
        "seguridad",
        "202612302100_par_i08_tarea_archivos",
        (
            "SELECT COUNT(*) FROM Sistema.Tarea "
            "WHERE Codigo = 'SIS_ARCHIVOS_PROGRAMADOS' AND Estado = 'A'"
        ),
    ),
    (
        "cooperativa",
        "202612311000_bpm_i01_niveles_configuracion",
        (
            "SELECT CASE WHEN COUNT(*) = 2 THEN 1 ELSE 0 END "
            "FROM Catalogo.TipoRelacionCliente "
            "WHERE Codigo IN ('SujetoCupo', 'Vinculado')"
        ),
    ),
    (
        "cooperativa",
        "202612311010_bpm_i01_voto_motivos",
        (
            "SELECT CASE WHEN COL_LENGTH(N'Credito.CreditoAprobacion', N'Motivos') "
            "IS NULL THEN 0 ELSE 1 END"
        ),
    ),
    (
        "cooperativa",
        "202612302200_par_i09_absorcion",
        "SELECT CASE WHEN OBJECT_ID(N'Sistema.Absorcion') IS NULL THEN 0 ELSE 1 END",
    ),
    (
        "cooperativa",
        "202612302300_par_i09_carga",
        "SELECT CASE WHEN OBJECT_ID(N'Sistema.AbsorcionCarga') IS NULL THEN 0 ELSE 1 END",
    ),
    (
        "cooperativa",
        "202612302400_par_i09_confirmacion",
        (
            "SELECT COUNT(*) FROM Transacciones.TipoTransaccion "
            "WHERE CodigoTipo = 'Saldo_Apertura'"
        ),
    ),
    (
        "seguridad",
        "202612302410_par_i09_aprobacion",
        (
            "SELECT COUNT(*) FROM Seguridad.TransaccionesInterfaz "
            "WHERE CodigoTransaccion = 'PAR-ABSORCION'"
        ),
    ),
    (
        "cooperativa",
        "202612310900_gob_i01_organos",
        (
            "SELECT CASE WHEN OBJECT_ID(N'Organizacion.OrganoGobierno') IS NULL "
            "THEN 0 ELSE 1 END"
        ),
    ),
    (
        "cooperativa",
        "202701020900_par_i04_tipos_propios",
        (
            "SELECT CASE WHEN OBJECT_ID(N'Transacciones.TransaccionTipoEntidad') IS NULL "
            "THEN 0 ELSE 1 END"
        ),
    ),
    (
        "cooperativa",
        "202701021000_par_i05_fecha_valor",
        (
            "SELECT CASE WHEN OBJECT_ID(N'Transacciones.ReversoFechaValor') IS NULL "
            "THEN 0 ELSE 1 END"
        ),
    ),
    (
        "cooperativa",
        "202701021400_cli_i05_requisitos_producto",
        (
            "SELECT CASE WHEN OBJECT_ID(N'Clientes.ExcepcionRequisito') IS NULL "
            "THEN 0 ELSE 1 END"
        ),
    ),
)

# Retira el esquema E201 (borra datos): se ensaya sobre las bases guardadas y se devuelven
# En orden de subida: la guarda de SeguridadDB corta antes de borrar nada
RETIRO_E201: tuple[tuple[DbName, str], ...] = (
    ("seguridad", "202701011010_retirar_corte_e201"),
    ("cooperativa", "202701011000_retirar_corte_e201"),
)
# Saldos y líneas de la cooperativa 1: los mismos antes y después del retiro
_SALDOS = (
    "SELECT (SELECT COUNT_BIG(*) FROM Contabilidad.CuentasContables), "
    "(SELECT SUM(Saldo) FROM Contabilidad.CuentasContables), "
    "(SELECT COUNT_BIG(*) FROM Contabilidad.MovimientosContables), "
    "(SELECT SUM(Monto) FROM Contabilidad.MovimientosContables)"
)

# Lo que la cooperativa 2 necesita y una copia puede no traer. Repetibles
MIGRACIONES_DATOS: tuple[tuple[DbName, str], ...] = (
    ("cooperativa", "202612281000_multientidad_entidad_varias_filas"),
    ("seguridad", "202612251000_plataforma_entidades"),
    ("seguridad", "202612251300_plataforma_modulos"),
)
# Carpeta del contenedor donde se guarda la copia mientras dura el ensayo con datos
_GUARDADO = "/var/opt/mssql/data"
ENTIDAD_B = 2
# Avisos que el despacho en segundo plano aún va a tocar: los reservados y los que vencen
# dentro de su presupuesto de 20 s. Los aplazados a más tarde no cambian nada solos.
_AVISOS_SIN_DESPACHAR = (
    " WHERE Estado = 'EnCurso' OR (Estado = 'Pendiente' "
    "AND ProximoUtc <= DATEADD(second, 20, SYSUTCDATETIME()))"
)
ESPERA_AVISOS_S = 120
# Errores propios: su texto solo lleva nombres de objetos e identificadores técnicos
_PROPIOS = {
    "FalloEnsayo",
    "ErrorDatos",
    "SemillaError",
    "ErrorContable",
    "ControlDescuadre",
}
_CODIGO_NEGOCIO = re.compile(r"[A-Z][A-Z0-9_]{2,60}(?::[A-Z0-9_]{1,60})?")

# Usuario de prueba de la copia
DUENO = "ensayo_db_owner"
# El usuario de respaldos real, con un login del contenedor
ADMIN = generar_aislamiento.USUARIO_RESPALDOS
# Lo que AdminRespaldos tiene en Azure antes de la fase 4
PERMISOS_ADMIN = {
    "[db_datareader]",
    "G CONNECT",
    "G VIEW DATABASE STATE",
    "G VIEW DEFINITION",
}
# Tabla de prueba: vive dentro de una transacción que siempre se revierte
SONDA = "dbo.ensayo_sonda"
# Lo que AdminRespaldos no puede hacer aunque tenga db_ddladmin; `{p}` es una política
PROHIBIDO = (
    "CREATE TABLE dbo.ensayo_nueva (x int)",
    "CREATE VIEW dbo.ensayo_vista AS SELECT 1 AS x",
    "CREATE PROCEDURE dbo.ensayo_proc AS SELECT 1",
    "CREATE SCHEMA ensayo_esquema",
    f"ALTER TABLE {SONDA} ADD y int",
    f"INSERT INTO {SONDA} DEFAULT VALUES",
    f"TRUNCATE TABLE {SONDA}",
    f"DROP TABLE {SONDA}",
    "ALTER SECURITY POLICY {p} WITH (STATE = OFF)",
    "DROP SECURITY POLICY {p}",
)
# db_ddladmin lo permite por pertenencia al rol, sin permiso que negar: se informa
TOLERADO = (f"DBCC CHECKIDENT (N'{SONDA}', RESEED, 100)",)

_MSG = re.compile(
    r"\bMsg (\d{1,6}), Level (\d{1,3}), State \d{1,3}[^\n]{0,200}?Line (\d{1,7})"
)
# Los THROW propios (57950-57999) llevan textos fijos
_PROPIO = re.compile(r"\bMsg (579[5-9]\d),[^\n]*\n([^\n]*)")
_CODIGO = re.compile(r"\bSQL\d{5}\b|\((\d{3,6})\)(?=\s*\(SQL|; \[)")
_OBJETO = re.compile(
    r"\b(?:constraint|index name|index|object name|object|table|column name|column)\s+"
    r"['\"]([\w.$]+)['\"]",
    re.IGNORECASE,
)
# Errores del propio sqlcmd (opción no admitida): no llevan datos
_CLIENTE = re.compile(r"^Sqlcmd: '-[^\n]*", re.MULTILINE)
_LARGO_CLAVE = re.compile(r"^Warning! The maximum key length[^\n]*", re.MULTILINE)


# De sqlpackage solo se publican códigos y estas plantillas, que han de coincidir con el
# mensaje entero: su salida trae texto libre con datos de filas
_NOMBRE = r"\[[\w$]{1,128}\]"
_PLANTILLAS = (
    (
        re.compile(
            r"User '[\w$]{1,128}' does not have permission to run DBCC SHOW_STATISTICS "
            rf"for object '({_NOMBRE}\.{_NOMBRE})'\."
        ),
        "sin permiso de SHOW_STATISTICS sobre {}",
    ),
    (
        re.compile(
            rf"Error validating element ({_NOMBRE}): User: {_NOMBRE} has an unresolved "
            rf"reference to Login ({_NOMBRE})\."
        ),
        "el usuario {} referencia sin resolver al login {}",
    ),
)
_AVISO_RLS = re.compile(
    r"The row-level security policies of this database restrict some users. ability to "
    r"access data in these tables: '[^'\n]*'\. Please verify that the credentials "
    r"you.re using have sufficient privileges to access all the data in these tables\."
)
# Lo que sqlpackage antepone a un mensaje
_PREFIJO = re.compile(
    r"(?:\*\*\* (?:Error \w{1,20} database:)?|(?:Error|Warning) SQL\d{5}: |"
    r"One or more errors occurred\. )"
)
_CODIGO_PAQUETE = re.compile(r"\bSQL\d{5}\b|\bMsg \d{1,5}\b")
OMITIDA = "línea omitida"


class FalloEnsayo(Exception):
    """El ensayo no puede seguir. El mensaje es apto para un log público."""


def resumir(salida: str) -> str:
    """Lo publicable de una salida o error del motor: números y nombres de objetos."""
    partes = [f"Msg {m[1]} nivel {m[2]} línea {m[3]}" for m in _MSG.finditer(salida)]
    partes += [f"{m[1]}: {m[2].strip()}" for m in _PROPIO.finditer(salida)]
    partes += [f"código {m[1] or m[0]}" for m in _CODIGO.finditer(salida)]
    partes += [f"objeto {m[1]}" for m in _OBJETO.finditer(salida)]
    partes += _CLIENTE.findall(salida)
    return "; ".join(dict.fromkeys(partes)) or "sin detalle publicable"


def _hallazgos(linea: str) -> list[tuple[int, str]]:
    """(orden, texto publicable) de una línea de sqlpackage."""
    codigos = list(dict.fromkeys(_CODIGO_PAQUETE.findall(linea)))
    resto = linea.strip()
    while prefijo := _PREFIJO.match(resto):
        resto = resto[prefijo.end() :]
    # Varios errores juntos llegan como «(uno) (otro)»
    juntos = resto.startswith("(") and resto.endswith(")")
    hallados = []
    for parte in resto[1:-1].split(") (") if juntos else [resto]:
        if _AVISO_RLS.fullmatch(parte):
            hallados.append((2, "aviso de RLS (tablas omitidas)"))
        for patron, texto in _PLANTILLAS:
            if m := patron.fullmatch(parte):
                hallados.append((0, " ".join([*codigos, texto.format(*m.groups())])))
    if not hallados:
        hallados = [(1, ", ".join(codigos)) if codigos else (3, OMITIDA)]
    return hallados


def mensajes(salida: str) -> str:
    """Lo publicable de un fallo de sqlpackage, primero la causa. Lista de permitidos."""
    hallados = [h for x in salida.splitlines() if x.strip() for h in _hallazgos(x)]
    textos = list(dict.fromkeys(t for _, t in sorted(hallados, key=lambda h: h[0])))
    if len(textos) > 12:
        textos = [*textos[:12], f"y {len(textos) - 12} más"]
    return " | ".join(textos) or "sin salida"


def describir(exc: BaseException) -> str:
    """Una excepción sin datos. Las propias (nombres de objetos) se muestran enteras."""
    if isinstance(exc, FalloEnsayo | ValueError) and not hasattr(exc, "orig"):
        return f"{type(exc).__name__}: {exc}"
    original = getattr(exc, "orig", exc)
    argumentos = getattr(original, "args", ())
    estado = str(argumentos[0]) if len(argumentos) > 1 else ""
    estado = f" {estado}" if re.fullmatch(r"\w{5}", estado) else ""
    return f"{type(exc).__name__}{estado}: {resumir(str(original))}"


def describir_datos(exc: BaseException) -> str:
    """Para el ensayo con datos: ni texto ni valores de la excepción, salvo el de los
    errores propios. Con los códigos de negocio y dónde falló, para no repetir el CI."""
    if isinstance(exc, HTTPException):
        detalle = exc.detail if isinstance(exc.detail, dict) else {}
        codigos = [detalle.get("code"), *(detalle.get("bloqueos") or [])]
        texto = f"HTTPException {exc.status_code}: " + ", ".join(
            c for c in codigos if isinstance(c, str) and _CODIGO_NEGOCIO.fullmatch(c)
        )
        if exc.__cause__ is not None:
            texto += f" ({describir_datos(exc.__cause__)})"
    elif isinstance(exc, ValidationError):
        # Modelo, campo y tipo de error: ni el mensaje ni el valor recibido
        campos = [
            ".".join(
                str(p) if isinstance(p, int) or str(p).isidentifier() else "?"
                for p in e["loc"]
            )
            + f" {e['type']}"
            for e in exc.errors(include_input=False, include_context=False)
        ]
        texto = f"ValidationError {exc.title}: {', '.join(campos[:8])}"
    elif type(exc).__name__ in _PROPIOS:
        texto = f"{type(exc).__name__}: {exc}"
        if exc.__cause__ is not None:
            texto += f" ({describir_datos(exc.__cause__)})"
    else:
        # pyodbc directo (BACKUP, RESTORE, cambios en B) no trae `orig`
        original = getattr(exc, "orig", exc if isinstance(exc, pyodbc.Error) else None)
        texto = type(exc).__name__
        if original is not None:
            texto += f": {resumir(str(original))}"
    lugares = [
        f"{Path(m.filename).relative_to(_BACKEND).as_posix()}:{m.lineno} {m.name}"
        for m in traceback.extract_tb(exc.__traceback__)
        if Path(m.filename).is_relative_to(_BACKEND)
        and "site-packages" not in m.filename
    ]
    return f"{texto} [{' < '.join(reversed(lugares[-4:]))}]" if lugares else texto


def cambios_de_huella(antes: dict[str, Any], despues: dict[str, Any]) -> list[str]:
    return sorted(
        t for t in set(antes) | set(despues) if antes.get(t) != despues.get(t)
    )


# Filas que siembra una migración: si queda aplicada (no estaba y no se revierte al
# final), la tabla termina con exactamente esas filas de más
SIEMBRA = {
    "202612281100_plataforma_alta_eventos": {"Auditoria.TipoEvento": 2},
    "202612291100_par_i06_eventos": {
        "Auditoria.TipoEvento": 12,
        "Sistema.Tarea": 1,
        "Seguridad.TransaccionesInterfaz": 1,
    },
    "202612291600_admin_segundo_aprobador": {"Seguridad.TransaccionesInterfaz": 2},
    "202612302410_par_i09_aprobacion": {"Seguridad.TransaccionesInterfaz": 1},
    "202612310910_gob_i01_eventos": {"Auditoria.TipoEvento": 8},
}


def filas_distintas(
    antes: dict[str, int], despues: dict[str, int], quedan: Sequence[str]
) -> list[str]:
    """Tablas cuyas filas no son las de antes más lo sembrado por las que `quedan`."""
    salida = []
    for tabla, n in antes.items():
        esperadas = n + sum(SIEMBRA.get(m, {}).get(tabla, 0) for m in quedan)
        # probar_fuga agrega la segunda entidad al registro
        if despues.get(tabla) != esperadas and tabla != "Organizacion.Entidad":
            salida.append(f"{tabla} pasó de {n} a {despues.get(tabla)}")
    return salida


def exigir_desechable(servidores: list[str], nombres: list[str]) -> None:
    if any(s not in {"localhost", "127.0.0.1"} for s in servidores) or any(
        not n.endswith(SUFIJO) for n in nombres
    ):
        raise FalloEnsayo(f"Solo corre contra bases *{SUFIJO} en localhost.")


def normalizar_modulo(definicion: str) -> str:
    """El motor guarda `CREATE OR ALTER` como `CREATE`: se comparan sin esa diferencia."""
    texto = re.sub(
        r"\bCREATE(\s+OR\s+ALTER)?\s+",
        "CREATE ",
        definicion.replace("\r\n", "\n"),
        count=1,
        flags=re.IGNORECASE,
    )
    return texto.strip()


def diferencias(antes: dict[str, set], despues: dict[str, set]) -> list[str]:
    """Qué cambió en el esquema, por nombre."""
    salida = []
    for parte, valores in antes.items():
        for signo, cambios in (
            ("falta", valores - despues[parte]),
            ("sobra", despues[parte] - valores),
        ):
            salida += sorted(f"{parte} {signo}: {v[0]}" for v in cambios)
    return salida


def sin_nombres_al_azar(esquema: dict[str, set]) -> dict[str, set]:
    """Para comparar una estructura recreada: sin los sufijos que el motor inventa ni los
    espacios de los módulos, y sin la evidencia del corte, que se conserva."""

    def limpio(valor: object) -> str:
        texto = " ".join(str(valor).replace("\\n", " ").split())
        return re.sub(r"__[0-9A-F]{8,16}(?![0-9A-F])", "", texto)

    return {
        parte: {
            (limpio(v[0]), limpio(v[1]))
            for v in valores
            if "EvidenciaCorteE201" not in v[0]
        }
        for parte, valores in esquema.items()
    }


def trae_migraciones(propias: int, con_contexto: int) -> bool:
    """La copia ya trae las migraciones de multientidad: la mayoría de las tablas Propia
    toman su DEFAULT del contexto. Una tabla creada así de origen no basta."""
    return con_contexto * 2 > propias


def fase3_completa(catalogo: multientidad_fase3.Catalogo) -> bool:
    """A la fase 3 no le queda nada que cambiar."""
    claves, foraneas = multientidad_fase3.transformar(catalogo)
    return (
        claves == catalogo.claves
        and foraneas == catalogo.foraneas
        and not multientidad_fase3.parchear(catalogo)
    )


def solo_sin_datos(salida: str) -> bool:
    """Salida 2 de probar_fuga admisible: lo único sin probar son tablas vacías. Sin líneas
    (mala configuración), sin ningún caso de una categoría o sin bloqueo comprobado, no."""
    faltan = [x for x in salida.splitlines() if x.startswith("sin probar: ")]
    return bool(faltan) and all(x.endswith(": sin datos") for x in faltan)


class DocumentosSinteticos:
    """Un documento por cooperativa en `coleccion`, con clave de cifrado de un solo uso:
    para comprobar que restaurar la 2 los recupera sin tocar los de la 1."""

    def __init__(self, coleccion: Any, entidad_b: int = ENTIDAD_B) -> None:
        self.coleccion = coleccion
        self.entidad_b = entidad_b
        clave = secrets.token_bytes(32)
        self.servicios = {
            e: ServicioDocumentos(AlmacenMongo(coleccion), clave, 10_000, e)
            for e in (1, entidad_b)
        }
        self.contenidos = {
            e: f"%PDF-1.4\n% sintetico {e}\n".encode() for e in self.servicios
        }
        self.claves = {
            e: s.guardar(
                self.contenidos[e], origen="ensayo", generado_por_sistema=True
            ).clave
            for e, s in self.servicios.items()
        }
        self.de_la_1 = self._de(1)

    def _de(self, id_entidad: int) -> list[str]:
        from scripts.datos_entidad import exportar_documentos

        return exportar_documentos(self.coleccion, id_entidad)

    def borrar(self, id_entidad: int) -> None:
        self.servicios[id_entidad].eliminar(self.claves[id_entidad], estricto=True)

    def comprobar(self) -> list[str]:
        fallos = []
        if self._de(1) != self.de_la_1:
            fallos.append("cambiaron los de la entidad 1")
        for e, servicio in self.servicios.items():
            try:
                if servicio.leer(self.claves[e]).contenido != self.contenidos[e]:
                    fallos.append(f"contenido distinto en la entidad {e}")
            except ErrorDocumento as exc:
                fallos.append(f"la entidad {e} no lee el suyo: {type(exc).__name__}")
            ajena = self.entidad_b if e == 1 else 1
            try:
                servicio.leer(self.claves[ajena])
                fallos.append(f"la entidad {e} lee un documento de la {ajena}")
            except DocumentoNoEncontrado:
                pass
        return fallos


class Ensayo:
    entidad_b = ENTIDAD_B

    def __init__(self, trabajo: Path) -> None:
        self.trabajo = trabajo
        self._carpeta = ""
        self.fallos: list[str] = []
        self.avisos: list[str] = []
        self.tiempos: list[tuple[str, float]] = []
        self.ajustes = get_settings()
        self.nombres = {b: getattr(self.ajustes, f"{b}_db_name") for b in BASES}
        self.contenedor = os.environ["SQL_CONTAINER"]
        self._sqlcmd = ""
        self.fase4_puesta = False

    # --- utilidades -------------------------------------------------------------------

    @contextmanager
    def paso(self, nombre: str) -> Iterator[None]:
        print(f"== {nombre}", flush=True)
        inicio = time.monotonic()
        try:
            yield
        finally:
            self.tiempos.append((nombre, time.monotonic() - inicio))
            print(f"   {self.tiempos[-1][1]:.1f} s", flush=True)

    def fallo(self, texto: str) -> None:
        self.fallos.append(texto)
        print(f"FALLO {texto}", flush=True)

    def aviso(self, texto: str) -> None:
        self.avisos.append(texto)
        print(f"aviso {texto}", flush=True)

    def _ejecutar(self, orden: list[str]) -> tuple[int, str]:
        r = subprocess.run(  # nosec B603
            orden, capture_output=True, encoding="utf-8", errors="replace", check=False
        )
        return r.returncode, r.stdout + r.stderr

    def _docker(self, *argumentos: str) -> str:
        codigo, salida = self._ejecutar(["docker", *argumentos])
        if codigo:
            raise FalloEnsayo(f"docker {argumentos[0]} falló")
        return salida

    def aplicar(self, base: str, *archivos: Path) -> None:
        """Cada guion con sqlcmd, en la misma sesión que la confirmación de base."""
        if not self._sqlcmd:
            self._sqlcmd = self._docker(
                "exec",
                self.contenedor,
                "sh",
                "-c",
                "ls /opt/mssql-tools18/bin/sqlcmd /opt/mssql-tools/bin/sqlcmd 2>/dev/null | head -n 1",
            ).strip()
            # Como tempfile.mkdtemp, pero dentro del contenedor
            self._carpeta = self._docker(
                "exec", self.contenedor, "mktemp", "-d"
            ).strip()
        nombre = self.nombres[base]
        # El archivo real, sin `-v` (en Linux sqlcmd puede no admitirlo)
        confirmar = self.trabajo / "confirmar.sql"
        confirmar.write_text(
            CONFIRMAR.read_text(encoding="utf-8").replace("$(BaseDestino)", nombre),
            encoding="utf-8",
        )
        self._docker("cp", str(confirmar), f"{self.contenedor}:{self._carpeta}/")
        for archivo in archivos:
            self._docker(
                "cp", str(archivo), f"{self.contenedor}:{self._carpeta}/guion.sql"
            )
            orden = ["docker", "exec", "-e", "SQLCMDPASSWORD", self.contenedor]
            orden += [self._sqlcmd, "-S", "localhost", "-U", "sa", "-C", "-b", "-I"]
            orden += ["-d", nombre]
            orden += ["-i", f"{self._carpeta}/confirmar.sql,{self._carpeta}/guion.sql"]
            codigo, salida = self._ejecutar(orden)
            for linea in _LARGO_CLAVE.findall(salida):
                self.aviso(f"{archivo.name}: {linea.strip()}")
            if codigo:
                raise FalloEnsayo(f"{base}, {archivo.name}: {resumir(salida)}")

    @contextmanager
    def conexion(self, base: str, nombre: str = "") -> Iterator[Any]:
        """Cursor propio, sin el contexto automático del pool de la aplicación."""
        cadena = self.ajustes.odbc_connection_string(base)  # pyright: ignore[reportArgumentType]
        if nombre:
            cadena = cadena.replace(
                f"DATABASE={self.nombres[base]};", f"DATABASE={nombre};"
            )
        conn = pyodbc.connect(cadena, autocommit=True)
        try:
            yield conn.cursor()
        finally:
            conn.close()

    def filas(self, base: str, sql: str, *params: Any, nombre: str = "") -> list:
        with self.conexion(base, nombre) as cursor:
            return cursor.execute(sql, *params).fetchall()

    def orden(self, base: str, *sentencias: str, nombre: str = "") -> None:
        with self.conexion(base, nombre) as cursor:
            for sql in sentencias:
                cursor.execute(sql)
                while cursor.nextset():
                    pass

    def verificar(self, etiqueta: str, funcion: Any, *args: Any) -> None:
        if funcion(*args):
            self.fallo(f"{etiqueta}: con fallos (ver arriba)")

    # --- esquema y filas --------------------------------------------------------------

    def esquema(self, base: DbName) -> dict[str, set]:
        with get_engine(base).connect() as conn:
            catalogo = multientidad_fase3.leer(conn, base)
        columnas = self.filas(
            base,
            "SELECT CONCAT(s.name, '.', t.name), d.definition FROM sys.columns AS c "
            "JOIN sys.tables AS t ON t.object_id = c.object_id "
            "JOIN sys.schemas AS s ON s.schema_id = t.schema_id "
            "LEFT JOIN sys.default_constraints AS d ON d.object_id = c.default_object_id "
            "WHERE c.name = N'IdEntidad'",
        )
        return {
            "clave": {
                (f"{k.esquema}.{k.tabla}.{k.nombre}", k) for k in catalogo.claves
            },
            "FK": {(f"{f.esquema}.{f.tabla}.{f.nombre}", f) for f in catalogo.foraneas},
            "módulo": {
                (n, normalizar_modulo(d)) for n, d in catalogo.modulos.items() if d
            },
            "IdEntidad": {(c[0], c[1]) for c in columnas},
            "grupo": {(f"{t[0]}.{t[1]}", g) for t, g in catalogo.grupos.items()},
        }

    def particiones(self, base: str, nombre: str = "") -> dict[str, int]:
        """Filas por tabla desde sys.partitions: las políticas no le afectan."""
        return {
            f[0]: f[1]
            for f in self.filas(
                base,
                "SELECT s.name + '.' + t.name, SUM(p.rows) FROM sys.tables AS t "
                "JOIN sys.schemas AS s ON s.schema_id = t.schema_id "
                "JOIN sys.partitions AS p ON p.object_id = t.object_id "
                "AND p.index_id IN (0, 1) GROUP BY s.name, t.name",
                nombre=nombre,
            )
        }

    def propias(self, base: str) -> list[str]:
        return [
            f"[{f[0]}].[{f[1]}]"
            for f in self.filas(
                base,
                "SELECT s.name, t.name FROM sys.tables AS t "
                "JOIN sys.schemas AS s ON s.schema_id = t.schema_id "
                "JOIN sys.extended_properties AS p ON p.class = 1 AND p.minor_id = 0 "
                "AND p.major_id = t.object_id AND p.name = N'multientidad' "
                "WHERE CONVERT(nvarchar(40), p.value) = N'Propia' ORDER BY 1, 2",
            )
        ]

    def contar(
        self,
        base: str,
        tablas: list[str],
        entidad: int | None,
        usuario: str = "",
        donde: str = "",
    ) -> dict[str, int]:
        with self.conexion(base) as cursor:
            if entidad is not None:
                # Con la variable declarada el driver no deduce el sql_variant
                cursor.execute(
                    "DECLARE @e smallint = ?; "
                    "EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = @e",
                    entidad,
                )
            if usuario:
                cursor.execute(f"EXECUTE AS USER = N'{usuario}'")
            return {
                t: cursor.execute(f"SELECT COUNT_BIG(*) FROM {t}{donde}").fetchval()  # nosec B608
                for t in tablas
            }

    # --- pasos ------------------------------------------------------------------------

    def preparar(self) -> None:
        for base in BASES:
            self.orden(
                base,
                "IF NOT EXISTS (SELECT 1 FROM sys.extended_properties WHERE class = 0 "
                "AND name = N'multientidad_desechable') EXEC sys.sp_addextendedproperty "
                "@name = N'multientidad_desechable', @value = 1;",
            )
        # Los guiones llegan en UTF-8 (tildes de los módulos) y con la base confirmada
        sonda = self.trabajo / "sonda.sql"
        sonda.write_text(
            "IF CONVERT(nvarchar(128), SESSION_CONTEXT(N'migration_database')) <> DB_NAME()\n"
            "    OR ISNULL(CONVERT(int, SESSION_CONTEXT(N'IdEntidad')), 0) <> 1\n"
            "    OR UNICODE(N'\u00fa') <> 250\n"
            "    THROW 57952, N'sqlcmd no confirma base y entidad o no lee UTF-8.', 1;\n",
            encoding="utf-8-sig",
        )
        for base in BASES:
            self.aplicar(base, sonda)
        if verificar_multientidad.main([]):
            raise FalloEnsayo("El respaldo no tiene la fase 1 completa (ver arriba).")

    # --- estado de partida ------------------------------------------------------------

    def politicas(self, base: str) -> list[tuple[str, bool]]:
        return [
            (f[0], bool(f[1]))
            for f in self.filas(
                base,
                "SELECT QUOTENAME(SCHEMA_NAME(schema_id)) + '.' + QUOTENAME(name), "
                "is_enabled FROM sys.security_policies",
            )
        ]

    def estado(self, base: str) -> tuple[bool, bool]:
        """(trae migraciones, trae algo de la fase 4). Solo lee el catálogo."""
        propias, con_contexto = self.filas(
            base,
            "SELECT COUNT(*), ISNULL(SUM(CASE WHEN LOWER(d.definition) "
            "LIKE N'%session[_]context%' THEN 1 ELSE 0 END), 0) FROM sys.tables AS t "
            "JOIN sys.extended_properties AS p ON p.class = 1 AND p.minor_id = 0 "
            "AND p.major_id = t.object_id AND p.name = N'multientidad' "
            "JOIN sys.columns AS c ON c.object_id = t.object_id AND c.name = N'IdEntidad' "
            "LEFT JOIN sys.default_constraints AS d ON d.object_id = c.default_object_id "
            "WHERE CONVERT(nvarchar(40), p.value) = N'Propia'",
        )[0]
        politicas = self.politicas(base)
        esquema = self.filas(
            base, f"SELECT SCHEMA_ID(N'{generar_aislamiento.ESQUEMA}')"
        )[0][0]
        previas = trae_migraciones(propias, con_contexto)
        print(
            f"   {base}: {con_contexto} de {propias} tablas Propia con DEFAULT por "
            f"contexto, {len(politicas)} políticas "
            f"({sum(activa for _, activa in politicas)} activas)"
        )
        return previas, bool(politicas) or esquema is not None

    def retirar_fase4(self, bases: list[DbName]) -> None:
        """Deja la copia sin políticas, como antes de la fase 4, con sus propios guiones.
        Las guardas de las reversiones exigen verlo todo."""
        carpeta = self.trabajo / "fase4_previa"
        self.generar_fase4(carpeta)
        self.fase4(carpeta, "10_politica_*.down.sql", bases=bases)
        for base in bases:
            # Las de un esquema que el generador ya no emite
            for politica, _ in self.politicas(base):
                self.aviso(f"{base}: política sin guion propio, retirada: {politica}")
                self.orden(base, f"DROP SECURITY POLICY {politica}")
        self.fase4(carpeta, "20_rol.down.sql", "00_base.down.sql", bases=bases)

    def pendientes(self, base: DbName) -> list[str]:
        """Las de `YA_APLICADA` que la copia todavía no trae."""
        return [
            n
            for n in MIGRACIONES[base]
            if n in YA_APLICADA and not self.filas(base, YA_APLICADA[n])[0][0]
        ]

    def migraciones(
        self,
        sentido: str,
        bases: Sequence[DbName] = BASES,
        solo: dict[DbName, list[str]] | None = None,
    ) -> None:
        for base in bases:
            nombres = MIGRACIONES[base] if solo is None else solo[base]
            if sentido == "down":
                nombres = nombres[::-1]
            carpeta = _BACKEND / "migrations" / base
            self.aplicar(base, *(carpeta / f"{n}.{sentido}.sql" for n in nombres))

    def fase3_ya_aplicada(self, base: DbName) -> bool:
        with get_engine(base).connect() as conn:
            return fase3_completa(multientidad_fase3.leer(conn, base))

    def generar_fase3(self, carpeta: Path) -> None:
        multientidad_fase3.main(["--salida", str(carpeta)])

    def fase3(self, carpeta: Path, sentido: str) -> None:
        for base in BASES:
            self.aplicar(base, carpeta / f"fase3_{base}.{sentido}.sql")

    def generar_fase4(self, carpeta: Path) -> None:
        if generar_aislamiento.main(["--salida", str(carpeta)]):
            raise FalloEnsayo("No se pudo generar la fase 4 (ver arriba).")

    def fase4(
        self, carpeta: Path, *patrones: str, bases: Sequence[DbName] = BASES
    ) -> None:
        for base in bases:
            for patron in patrones:
                self.aplicar(base, *sorted((carpeta / base).glob(patron)))

    def aislamiento(
        self,
        reales: dict[str, dict[str, int]],
        por_entidad: dict[str, dict[int, dict[str, int]]],
    ) -> None:
        """Criterio 4: dbo y db_owner sin filas ajenas; el usuario de respaldo, todas."""
        for base in BASES:
            tablas = list(reales[base])
            con_datos = sum(1 for n in reales[base].values() if n)
            self.orden(
                base,
                f"CREATE USER {DUENO} WITHOUT LOGIN",
                f"ALTER ROLE db_owner ADD MEMBER {DUENO}",
            )
            for usuario, quien in (("", "dbo"), (DUENO, "miembro de db_owner")):
                for entidad, caso, esperadas in (
                    (None, "sin contexto", None),
                    (2, "entidad 2", por_entidad[base][2]),
                    (1, "entidad 1", por_entidad[base][1]),
                ):
                    vistas = self.contar(base, tablas, entidad, usuario)
                    malas = [
                        t
                        for t, n in vistas.items()
                        if n != (esperadas[t] if esperadas else 0)
                    ]
                    print(
                        f"   {base} · {quien} · {caso}: {len(tablas)} tablas Propia "
                        f"({con_datos} con datos), {len(malas)} distintas de lo esperado"
                    )
                    if malas:
                        self.fallo(
                            f"{base} · {quien} · {caso}: {', '.join(malas[:20])}"
                        )
            existe = self.filas(
                base, "SELECT DATABASE_PRINCIPAL_ID(N'AdminRespaldos')"
            )[0][0]
            if existe is None:
                self.aviso(f"{base}: AdminRespaldos no existe como usuario en la copia")
                continue
            try:
                vistas = self.contar(base, tablas, None, "AdminRespaldos")
            except pyodbc.Error as exc:
                self.fallo(f"{base}: AdminRespaldos no pudo contar: {describir(exc)}")
                continue
            malas = [t for t, n in vistas.items() if n != reales[base][t]]
            print(f"   {base} · AdminRespaldos: {len(malas)} tablas con filas de menos")
            if malas:
                self.fallo(
                    f"{base} · AdminRespaldos no ve todo: {', '.join(malas[:20])}"
                )

    def insercion(self, base: str, reales: dict[str, int]) -> None:
        """Un INSERT sin IdEntidad con contexto 2 queda en la entidad 2. Copia una fila de
        una tabla Propia sin FK a otra Propia, con las políticas activas, y la revierte."""
        candidatas = self.filas(
            base,
            "SELECT QUOTENAME(s.name) + '.' + QUOTENAME(t.name), "
            "STRING_AGG(CONVERT(nvarchar(max), QUOTENAME(c.name)), ', ') "
            "FROM sys.tables AS t "
            "JOIN sys.schemas AS s ON s.schema_id = t.schema_id "
            "JOIN sys.columns AS c ON c.object_id = t.object_id "
            "WHERE c.name <> N'IdEntidad' AND c.is_identity = 0 AND c.is_computed = 0 "
            "AND c.system_type_id <> 189 AND c.generated_always_type = 0 "
            "AND NOT EXISTS (SELECT 1 FROM sys.foreign_keys AS f "
            "JOIN sys.extended_properties AS p ON p.class = 1 AND p.minor_id = 0 "
            "AND p.major_id = f.referenced_object_id AND p.name = N'multientidad' "
            "WHERE f.parent_object_id = t.object_id "
            "AND CONVERT(nvarchar(40), p.value) = N'Propia') "
            "GROUP BY s.name, t.name ORDER BY 1",
        )
        contexto = "EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = "
        ultimo = "ninguna tabla candidata con datos"
        for tabla, columnas in candidatas:
            if not reales.get(tabla):
                continue
            try:
                with self.conexion(base) as cursor:
                    ajenas = f"SELECT COUNT_BIG(*) FROM {tabla} WHERE IdEntidad = 2"  # nosec B608
                    for sql in (
                        "DECLARE @e smallint = 1; " + contexto + "@e",
                        f"SELECT TOP (1) {columnas} INTO #muestra FROM {tabla}",  # nosec B608
                        "DECLARE @e smallint = 2; " + contexto + "@e",
                        "BEGIN TRANSACTION",
                    ):
                        cursor.execute(sql)
                        while cursor.nextset():
                            pass

                    def contar(consulta: str = ajenas) -> int:
                        return cursor.execute(consulta).fetchval()

                    antes = contar()
                    for sql in (
                        f"INSERT INTO {tabla} ({columnas}) SELECT {columnas} FROM #muestra",  # nosec B608
                    ):
                        cursor.execute(sql)
                        while cursor.nextset():
                            pass
                    quedan = contar() - antes
                    cursor.execute("ROLLBACK TRANSACTION")
            except pyodbc.Error as exc:
                # Únicos, disparadores o FK de esa tabla: se prueba con otra
                ultimo = f"{tabla}: {describir(exc)}"
                continue
            if quedan == 1:
                print(
                    f"   {base}: INSERT sin IdEntidad en {tabla} queda en la entidad 2"
                )
                return
            ultimo = f"{tabla}: {quedan} filas en la entidad 2"
        self.fallo(f"{base}: sin probar el INSERT con contexto 2 ({ultimo})")

    def _login(self, base: str, login: str) -> str:
        clave = f"Aa1!{secrets.token_hex(16)}"
        self.orden(
            base,
            f"CREATE LOGIN {login} WITH PASSWORD = N'{clave}', CHECK_POLICY = OFF",
        )
        return clave

    def permisos_de(self, base: str) -> set[str]:
        """Roles, permisos y negaciones de base de AdminRespaldos."""
        quien = f"DATABASE_PRINCIPAL_ID(N'{ADMIN}')"
        return {
            f[0]
            for f in self.filas(
                base,
                "SELECT QUOTENAME(r.name) FROM sys.database_role_members AS m "  # nosec B608
                "JOIN sys.database_principals AS r "
                "ON r.principal_id = m.role_principal_id "
                f"WHERE m.member_principal_id = {quien} "
                "UNION ALL SELECT CONCAT(state, ' ', permission_name) "
                "COLLATE DATABASE_DEFAULT FROM sys.database_permissions "
                f"WHERE class = 0 AND grantee_principal_id = {quien}",
            )
        }

    def efectivos(self, base: str) -> set[str]:
        """Permisos de base que AdminRespaldos tiene de hecho."""
        with self.conexion(base) as cursor:
            cursor.execute(f"EXECUTE AS USER = N'{ADMIN}'")
            return {
                f[0]
                for f in cursor.execute(
                    "SELECT permission_name FROM sys.fn_my_permissions(NULL, 'DATABASE')"
                ).fetchall()
            }

    def admin_de_la_copia(self, base: str) -> tuple[str, str]:
        """(login, clave) del contenedor para el AdminRespaldos restaurado."""
        if self.filas(base, f"SELECT DATABASE_PRINCIPAL_ID(N'{ADMIN}')")[0][0] is None:
            raise FalloEnsayo(f"{ADMIN} no existe como usuario en la copia")
        antes = self.permisos_de(base)
        distintos = len(PERMISOS_ADMIN ^ antes)
        if distintos:
            self.aviso(f"{base}: {ADMIN} difiere de lo esperado ({distintos})")
        else:
            print(f"   {base} · {ADMIN} coincide con lo esperado")
        login = f"ensayo_admin_{base}"
        clave = f"Aa1!{secrets.token_hex(16)}"
        self.orden(
            base,
            f"CREATE LOGIN {login} WITH PASSWORD = N'{clave}', CHECK_POLICY = OFF",
        )
        try:
            self.orden(base, f"ALTER USER {ADMIN} WITH LOGIN = {login}")
        except pyodbc.Error:
            # Un usuario contenido o sin login no se reasigna: se rehace igual
            roles = [p for p in antes if p.startswith("[")]
            self.orden(
                base,
                f"DROP USER {ADMIN}",
                f"CREATE USER {ADMIN} FOR LOGIN {login}",
                *(f"ALTER ROLE {r} ADD MEMBER {ADMIN}" for r in roles),
                *(f"GRANT {p[2:]} TO {ADMIN}" for p in antes if p.startswith("G ")),
            )
        return login, clave

    def _sqlpackage(self, *argumentos: str) -> str:
        """Vacío si terminó bien; si no, lo publicable del error."""
        codigo, salida = self._ejecutar(["sqlpackage", *argumentos])
        if not codigo:
            return ""
        return f"salida {codigo}; {mensajes(salida)}"

    def exportar(self, base: DbName, login: str, clave: str, archivo: Path) -> str:
        cadena = (
            f"Server=localhost,1433;Database={self.nombres[base]};Encrypt=False;"
            f"TrustServerCertificate=True;User ID={login};Password={clave}"
        )
        return self._sqlpackage(
            "/Action:Export",
            f"/TargetFile:{archivo}",
            f"/SourceConnectionString:{cadena}",
        )

    def exportar_admin(
        self, base: DbName, credencial: tuple[str, str], momento: str
    ) -> Path | None:
        with self.paso(f"respaldo {base} {momento}: exportar con {ADMIN}"):
            archivo = self.trabajo / f"{base}.bacpac"
            error = self.exportar(base, *credencial, archivo)
        if error:
            self.fallo(f"respaldo {base} {momento}: {error}")
            return None
        return archivo

    def sin_el_rol(self, base: DbName, credencial: tuple[str, str]) -> None:
        """Control: sin db_ddladmin la exportación con políticas tiene que fallar."""
        rol = generar_aislamiento.ROL_ESTADISTICAS
        self.orden(base, f"ALTER ROLE {rol} DROP MEMBER {ADMIN}")
        try:
            with self.paso(f"respaldo {base}: control sin {rol}"):
                error = self.exportar(
                    base, *credencial, self.trabajo / "control.bacpac"
                )
        finally:
            self.orden(base, f"ALTER ROLE {rol} ADD MEMBER {ADMIN}")
        if "SHOW_STATISTICS" in error:
            print(f"   {base}: sin {rol} no exporta (DBCC SHOW_STATISTICS)")
        else:
            self.aviso(f"respaldo {base} sin {rol}: {error or 'exporta igual'}")

    def intentar(self, base: str, sql: str, usuario: str = "") -> str:
        """Número de error de una sentencia, o vacío si pasa. Siempre se revierte."""
        with self.conexion(base) as cursor:
            cursor.execute("BEGIN TRANSACTION")
            try:
                cursor.execute(f"CREATE TABLE {SONDA} (x int IDENTITY)")
                if usuario:
                    cursor.execute(f"EXECUTE AS USER = N'{usuario}'")
                try:
                    cursor.execute(sql)
                    while cursor.nextset():
                        pass
                    return ""
                except pyodbc.Error as exc:
                    numero = re.search(r"\((\d+)\) \(SQL", str(exc))
                    return numero[1] if numero else "sin número"
                finally:
                    if usuario:
                        cursor.execute("REVERT")
            finally:
                cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK")

    def negaciones(self, base: str) -> None:
        """AdminRespaldos no cambia esquema, datos ni políticas. Cada sentencia pasa como
        dbo: si le falla a él, es por permisos."""
        politica = self.filas(
            base,
            "SELECT TOP 1 QUOTENAME(SCHEMA_NAME(schema_id)) + '.' + QUOTENAME(name) "
            "FROM sys.security_policies WHERE is_enabled = 1",
        )[0][0]
        for plantilla in PROHIBIDO + TOLERADO:
            sql = plantilla.replace("{p}", politica)
            que = plantilla.replace(" {p}", "")
            control = self.intentar(base, sql)
            if control:
                self.fallo(f"{base}: {que} falla también como dbo ({control})")
                continue
            error = self.intentar(base, sql, ADMIN)
            print(
                f"   {base} · {ADMIN} · {que}: {'error ' + error if error else 'PASA'}"
            )
            if error:
                continue
            if plantilla in TOLERADO:
                self.aviso(f"{base}: {ADMIN} puede ejecutar {que}")
            else:
                self.fallo(f"{base}: {ADMIN} puede ejecutar {que}")

    def respaldar(self, base: DbName, credencial: tuple[str, str]) -> None:
        """Con las políticas activas: exporta, importa el BACPAC en otra base y compara
        filas."""
        origen = self.particiones(base)
        archivo = self.exportar_admin(base, credencial, "con políticas activas")
        if archivo is None:
            return
        self.sin_el_rol(base, credencial)
        copia = f"{base}_reimport"
        destino = (
            f"Server=localhost,1433;Database={copia};Encrypt=False;"
            "TrustServerCertificate=True;User ID=sa;"
            f"Password={os.environ['SQLCMDPASSWORD']}"
        )
        with self.paso(f"respaldo {base}: importar"):
            error = self._sqlpackage(
                "/Action:Import",
                f"/SourceFile:{archivo}",
                f"/TargetConnectionString:{destino}",
            )
        if error:
            self.fallo(f"respaldo {base}, importar: {error}")
            return
        restaurado = self.particiones(base, copia)
        malas = sorted(t for t, n in origen.items() if restaurado.get(t) != n)
        print(
            f"   {base}: {len(origen)} tablas, {sum(origen.values())} filas en la copia, "
            f"{sum(restaurado.values())} en el respaldo reimportado"
        )
        if malas:
            self.fallo(f"respaldo {base} incompleto: {', '.join(malas[:20])}")

    def fuga(self, base: DbName) -> None:
        os.environ["FUGA_ODBC"] = self.ajustes.odbc_connection_string(base)
        salida = io.StringIO()
        try:
            with contextlib.redirect_stdout(salida):
                codigo = probar_fuga.main()
        except Exception as exc:  # noqa: BLE001 - que sigan la bajada y la reversión
            self.fallo(f"probar_fuga {base}: {describir(exc)}")
            return
        finally:
            print(salida.getvalue(), end="")
        if codigo == 2 and solo_sin_datos(salida.getvalue()):
            self.aviso(f"probar_fuga {base}: tablas sin datos quedan sin probar")
        elif codigo:
            self.fallo(f"probar_fuga {base}: salida {codigo}")

    def fugas(self) -> None:
        for base in BASES:
            with self.paso(f"probar_fuga {base}"):
                self.fuga(base)

    def reponer_fase4(self) -> None:
        """Tras un fallo, para que la prueba de fuga encuentre las políticas."""
        try:
            with self.paso("reponer la fase 4 antes de la prueba de fuga"):
                carpeta = self.trabajo / "fase4_reposicion"
                self.generar_fase4(carpeta)
                # Pudo quedar alguna activa: los guiones de subida no la recrean
                self.fase4(carpeta, "10_politica_*.down.sql")
                self.fase4(
                    carpeta, "00_base.up.sql", "10_politica_*.up.sql", "20_rol.up.sql"
                )
                self.fase4(carpeta, "activar_*.sql")
        except Exception as exc:  # noqa: BLE001 - la prueba de fuga corre igual
            self.fallo(f"no se pudo reponer la fase 4: {describir(exc)}")

    # --- cooperativa 2 con datos ------------------------------------------------------

    def guardar(self, base: str) -> None:
        nombre = self.nombres[base]
        self.orden(
            base,
            f"BACKUP DATABASE [{nombre}] TO DISK = N'{_GUARDADO}/{nombre}.bak' "
            "WITH COPY_ONLY, INIT, FORMAT",
            nombre="master",
        )

    def devolver(self, base: DbName) -> None:
        """La base como estaba en `guardar`."""
        nombre = self.nombres[base]
        get_engine(base).dispose()
        try:
            self.orden(
                base,
                f"ALTER DATABASE [{nombre}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE",
                f"RESTORE DATABASE [{nombre}] FROM DISK = "
                f"N'{_GUARDADO}/{nombre}.bak' WITH REPLACE",
                nombre="master",
            )
        except Exception:
            # Que un fallo al reabrirla no tape el de la restauración
            with contextlib.suppress(Exception):
                self.multiusuario(base)
            raise
        self.multiusuario(base)

    def multiusuario(self, base: str) -> None:
        self.orden(
            base,
            f"ALTER DATABASE [{self.nombres[base]}] SET MULTI_USER",
            nombre="master",
        )

    def preparar_datos(self) -> None:
        for base, migracion in MIGRACIONES_DATOS:
            self.aplicar(base, _BACKEND / "migrations" / base / f"{migracion}.up.sql")
        for base in BASES:
            # datos_entidad exporta con SNAPSHOT y la copia importada puede no traerlo
            self.orden(
                base,
                f"ALTER DATABASE [{self.nombres[base]}] SET ALLOW_SNAPSHOT_ISOLATION ON",
                nombre="master",
            )
        # Sin MongoDB no se cargan documentos: los socios sintéticos no se activarían.
        # La cooperativa 2 copia el valor al sembrarse
        with en_entidad(Entidad(1)), get_engine("cooperativa").begin() as conn:
            if general.valor(conn, "CLI_EXIGE_ARCHIVOS", hoy()) is True:
                general.programar(
                    conn, "CLI_EXIGE_ARCHIVOS", "false", hoy(), actor="user_ensayo"
                )
                self.aviso("datos en B: la copia exige archivos; se desactiva")

    def destinos(self) -> dict[str, tuple[str, str]]:
        """(servidor, base) como los ve el motor: los piden las confirmaciones."""
        from scripts.datos_entidad import MotorSql

        salida = {}
        for base in BASES:
            with en_entidad(Entidad(1)), get_engine(base).connect() as conn:
                servidor, nombre, _ = MotorSql().base(conn)
            salida[base] = (servidor, nombre)
        return salida

    def huellas(self, id_entidad: int) -> dict[str, Any]:
        """Filas, sumas y huella de cada tabla de una entidad, en las dos bases."""
        from scripts import datos_entidad

        salida: dict[str, Any] = {}
        motor = datos_entidad.MotorSql()
        for base, engine in datos_entidad.motores_desde(None).items():
            with engine.connect() as conn:
                meta = datos_entidad.exportar_base(motor, conn, id_entidad, base).meta
                conn.rollback()
            salida |= {f"{base}.{t}": v["huella"] for t, v in meta["tablas"].items()}
        return salida

    def sin_cambios(self, que: str, antes: dict, despues: dict) -> None:
        if tablas := cambios_de_huella(antes, despues):
            self.fallo(f"{que}: cambiaron {', '.join(tablas[:20])}")

    def semillas_dos_veces(self) -> None:
        from scripts import datos_sinteticos

        datos_sinteticos.verificar_requisitos(self.entidad_b)
        datos_sinteticos.registrar_entidad_b(self.entidad_b)
        a = self.huellas(1)
        primera = sembrar(self.entidad_b, plantilla=1)
        b = self.huellas(self.entidad_b)
        segunda = sembrar(self.entidad_b, plantilla=1)
        entidades.reiniciar_registro()
        print(
            f"   semillas: {sum(primera.insertadas.values())} filas y "
            f"{sum(segunda.insertadas.values())} al repetir; "
            f"omitidas {primera.omitidas or 'ninguna'}"
        )
        if sum(segunda.insertadas.values()):
            self.fallo("semillas: la segunda siembra insertó filas")
        self.sin_cambios(
            "semillas repetidas, entidad B", b, self.huellas(self.entidad_b)
        )
        self.sin_cambios("semillas, entidad 1", a, self.huellas(1))

    def esperar_avisos(self) -> None:
        """Los avisos se envían en otro hilo al confirmar cada operación: sus intentos
        siguen entrando después de generar. Se espera antes de contar filas."""

        def quedan() -> int:
            return sum(
                self.contar(
                    "cooperativa",
                    ["Notificaciones.Envio"],
                    entidad,
                    donde=_AVISOS_SIN_DESPACHAR,
                )["Notificaciones.Envio"]
                for entidad in (1, self.entidad_b)
            )

        limite = time.monotonic() + ESPERA_AVISOS_S
        pendientes = quedan()
        print(f"   avisos sin despachar: {pendientes}")
        while pendientes:
            if time.monotonic() >= limite:
                self.fallo(f"avisos sin despachar tras la espera: {pendientes}")
                return
            time.sleep(0.5)
            pendientes = quedan()

    def sinteticos_dos_veces(self) -> None:
        from scripts import datos_sinteticos

        confirmar = self.destinos()
        datos_sinteticos.generar(confirmar, self.entidad_b)
        self.esperar_avisos()
        filas = self.particiones("cooperativa")
        segunda = datos_sinteticos.generar(confirmar, self.entidad_b)
        self.esperar_avisos()
        if nuevos := sum(r.movimientos_nuevos for r in segunda):
            self.fallo(f"datos sintéticos repetidos: {nuevos} movimientos nuevos")
        despues = self.particiones("cooperativa")
        if distintas := cambios_de_huella(filas, despues):
            self.fallo(
                f"datos sintéticos repetidos: cambian {', '.join(distintas[:20])}"
            )
        for entidad in (1, self.entidad_b):
            socios = self.contar(
                "cooperativa",
                ["Clientes.Cliente"],
                entidad,
                donde=" WHERE Identificacion LIKE 'SINT[0-9][0-9][0-9][0-9][0-9][0-9]'",
            )["Clientes.Cliente"]
            print(f"   entidad {entidad}: {socios} socios sintéticos visibles")
            if socios != datos_sinteticos.SOCIOS:
                self.fallo(f"datos sintéticos: la entidad {entidad} ve {socios} socios")

    def consultar_desde_cada_una(self) -> None:
        """Socios y bitácora por los módulos de la aplicación: lo de una no sale en la
        otra, ni en la búsqueda ni pidiéndolo por su id."""
        from app.modules.auditoria import repository as bitacora
        from app.modules.clientes import service as clientes
        from app.modules.clientes.schemas import ClienteBusqueda

        socios: dict[int, set[int]] = {}
        marcas = {e: f"ensayo-consulta-{e}" for e in (1, self.entidad_b)}
        for e, marca in marcas.items():
            with en_entidad(Entidad(e)):
                with get_engine("cooperativa").connect() as conn:
                    pagina = clientes.listar_clientes(
                        conn, ClienteBusqueda(nombre="Sintetico", page_size=100)
                    )
                    socios[e] = {c.id_cliente for c in pagina.items}
                # Un evento propio: la siembra no garantiza ninguno en SeguridadDB
                with get_engine("seguridad").begin() as conn:
                    audit.registrar_en_transaccion(
                        conn,
                        audit.EventoAuditoria(
                            accion="CLI_EXPORTACION",
                            tabla="Clientes.Cliente",
                            id_registro=marca,
                            resultado="Exitoso",
                            usuario=None,
                            ip="127.0.0.1",
                            descripcion="Evento sintetico del ensayo",
                        ),
                    )
        a, b = socios[1], socios[self.entidad_b]
        print(
            f"   socios: {len(a)} vistos desde la 1 y {len(b)} desde la {self.entidad_b}"
        )
        if not a or not b:
            self.fallo("consulta por módulo, socios: sin datos en alguna entidad")
        if a & b:
            self.fallo(f"consulta por módulo, socios: {len(a & b)} en las dos")

        rango = {"desde": hoy() - timedelta(days=1), "hasta": hoy()}
        eventos: dict[tuple[int, int], list[int]] = {}
        for e in marcas:
            with en_entidad(Entidad(e)), get_engine("seguridad").connect() as conn:
                for de, marca in marcas.items():
                    filtros = {**rango, "id_objetivo": marca}
                    filas, _ = bitacora.buscar_eventos(conn, filtros, None, 1, 10)
                    eventos[e, de] = [int(f["AuditoriaID"]) for f in filas]
        for (e, de), ids in eventos.items():
            if e == de and not ids:
                self.fallo(f"consulta por módulo: la {e} no ve su evento")
            if e != de and ids:
                self.fallo(f"consulta por módulo: la {e} ve un evento de la {de}")
        with en_entidad(Entidad(self.entidad_b)):
            if a:
                with get_engine("cooperativa").connect() as conn:
                    try:
                        clientes.obtener_cliente(conn, min(a))
                        self.fallo("consulta por módulo: la 2 abre un socio de la 1")
                    except HTTPException as exc:
                        if exc.status_code != 404:
                            raise
            if eventos[1, 1]:
                with get_engine("seguridad").connect() as conn:
                    if bitacora.obtener_evento(conn, eventos[1, 1][0]) is not None:
                        self.fallo("consulta por módulo: B abre un evento ajeno")

    def documentos(self) -> Any:
        """Colección vacía del MongoDB desechable. `coleccion_desde` exige el sufijo."""
        from scripts import datos_entidad

        uri = os.environ.get("ENSAYO_MONGO_URI", "")
        if urlsplit(uri).netloc != SERVIDOR_DOCUMENTOS:
            raise FalloEnsayo("ENSAYO_MONGO_URI: falta o no es el MongoDB del ensayo")
        coleccion = datos_entidad.coleccion_desde(
            {"DATOS_ENTIDAD_MONGO_URI": uri, "DATOS_ENTIDAD_MONGO_DB": BASE_DOCUMENTOS},
            (SERVIDOR_DOCUMENTOS, BASE_DOCUMENTOS),
        )
        if coleccion is None:
            raise FalloEnsayo("sin colección de documentos")
        coleccion.delete_many({})
        return coleccion

    def alterar_b(self) -> None:
        """Un cambio en cada base de la cooperativa B, para que restaurar tenga qué hacer.
        Sobre filas de la siembra: no depende de que los datos sintéticos salieran."""
        with self.conexion("cooperativa") as cursor:
            cursor.execute(
                "DECLARE @e smallint = ?; "
                "EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = @e",
                self.entidad_b,
            )
            cursor.execute(
                "UPDATE Organizacion.Agencia SET Telefono = '000000000' "
                "WHERE IdEntidad = ? AND TipoAgencia = 'Matriz'",
                self.entidad_b,
            )
        with self.conexion("seguridad") as cursor:
            cursor.execute(
                "INSERT INTO Organizacion.EntidadModulo (IdEntidad, Modulo) "
                "VALUES (?, 'ensayo')",
                self.entidad_b,
            )

    def restaurar_b(self) -> None:
        """Exporta la cooperativa B con sus documentos, la cambia, la restaura sola y
        compara las dos."""
        from scripts import datos_entidad

        archivo = self.trabajo / f"entidad_{self.entidad_b}.zip"
        motor = datos_entidad.MotorSql()
        motores = datos_entidad.motores_desde(None)
        coleccion = self.documentos()
        documentos = DocumentosSinteticos(coleccion, self.entidad_b)
        a, b = self.huellas(1), self.huellas(self.entidad_b)
        datos_entidad.exportar(motor, motores, archivo, self.entidad_b, coleccion)
        self.alterar_b()
        documentos.borrar(self.entidad_b)
        alterada = cambios_de_huella(b, self.huellas(self.entidad_b))
        for base in BASES:
            if not any(t.startswith(f"{base}.") for t in alterada):
                self.fallo(f"restaurar la entidad B: no se pudo cambiar {base}")
        resumen = datos_entidad.importar(
            motor,
            motores,
            archivo,
            coleccion,
            id_entidad=self.entidad_b,
            confirmar=self.destinos(),
            reemplazar=True,
        )
        for base in BASES:
            print(f"   restaurar la entidad B, {base}: {resumen[base]}")
            if resumen[base] == "ya restaurada":
                self.fallo(f"restaurar la entidad B: {base} no restauró nada")
        self.sin_cambios("entidad B restaurada", b, self.huellas(self.entidad_b))
        self.sin_cambios("restaurar B, entidad 1", a, self.huellas(1))
        for fallo in documentos.comprobar():
            self.fallo(f"restaurar la entidad B, documentos: {fallo}")
        print(f"   restaurar la entidad B, documentos: {resumen.get('documentos')}")
        archivo.unlink()

    def probar_con_datos(self) -> None:
        """Cada parte por separado: un ciclo de CI informa de todo lo que falle."""

        def fugas() -> None:
            for base in BASES:
                self.fuga(base)

        for nombre, parte in (
            ("preparar", self.preparar_datos),
            ("semillas dos veces", self.semillas_dos_veces),
            ("datos sintéticos dos veces", self.sinteticos_dos_veces),
            ("consulta desde cada cooperativa", self.consultar_desde_cada_una),
            ("probar_fuga", fugas),
            ("fuga por API", self.fuga_por_api),
            ("criterios con dos cooperativas", self.criterios),
            ("lotes por archivo", self.lotes),
            ("exportar y restaurar la entidad B", self.restaurar_b),
        ):
            try:
                with self.paso(f"datos en B: {nombre}"):
                    parte()
            except Exception as exc:  # noqa: BLE001 - que sigan las demás partes
                self.fallo(f"datos en B, {nombre}: {describir_datos(exc)}")

    def fuga_por_api(self) -> None:
        """A pide cada ruta con ids de B."""
        self._aparte("fuga por API", "scripts.probar_fuga_api")

    def criterios(self) -> None:
        """Depósitos, reportes, tareas, cierre e integridad con las dos."""
        self._aparte("criterios AIS", "scripts.probar_criterios_ais")

    def lotes(self) -> None:
        """Carga, rechazo, reproceso y no repetición (PAR-I08) y absorción (PAR-I09)."""
        self._aparte("lotes", "scripts.probar_lotes")
        self._aparte("absorción", "scripts.probar_absorcion")
        self._aparte("menores", "scripts.probar_menores")

    def _aparte(self, que: str, modulo: str) -> None:
        """Proceso aparte: simula WorkOS en memoria. Solo se publican sus líneas
        propias: criterios, nombres de rutas, tablas y conteos."""
        proceso = subprocess.run(  # nosec B603
            [sys.executable, "-m", modulo],
            cwd=_BACKEND,
            env={**os.environ, "ENSAYO_ID_ENTIDAD_B": str(self.entidad_b)},
            capture_output=True,
            text=True,
            timeout=1200,
            check=False,
        )
        fallos = 0
        for linea in proceso.stdout.splitlines():
            if linea.startswith("fallo: "):
                fallos += 1
                self.fallo(f"{que}: {linea.removeprefix('fallo: ')}")
            elif linea.startswith(("rutas pedidas", "criterio ", "aviso: ")):
                self.aviso(f"{que}: {linea.removeprefix('aviso: ')}")
        if proceso.returncode and not fallos:
            self.fallo(f"{que}: salida {proceso.returncode} sin detalle")

    def b_es_real(self, id_entidad: int) -> bool:
        """La copia trae en ese ID una cooperativa distinta de la del ensayo."""
        from scripts import datos_sinteticos
        from scripts.datos_entidad import ErrorDatos

        try:
            datos_sinteticos.verificar_entidad_b(id_entidad)
        except ErrorDatos:
            return True
        return False

    def elegir_entidad_b(self) -> int:
        if not self.b_es_real(ENTIDAD_B):
            return ENTIDAD_B
        [(mayor_id,)] = self.filas(
            "seguridad", "SELECT MAX(IdEntidad) FROM Organizacion.Entidad"
        )
        candidato = int(mayor_id or ENTIDAD_B) + 1
        if candidato > 32767 or self.b_es_real(candidato):
            raise FalloEnsayo("no hay un ID libre verificado para la entidad sintética")
        return candidato

    def datos_en_b(self) -> bool:
        """False: la copia no volvió a su estado previo y no se puede revertir."""
        try:
            self.entidad_b = self.elegir_entidad_b()
        except Exception as exc:  # noqa: BLE001 - sin destino verificado no se escribe
            self.fallo(f"datos en B: NO ENSAYADO, {describir_datos(exc)}")
            return True
        try:
            with self.paso("datos en B: guardar la copia"):
                for base in BASES:
                    self.guardar(base)
        except Exception as exc:  # noqa: BLE001 - sin copia guardada no se escribe
            self.fallo(f"datos en B: no se pudo guardar la copia: {describir(exc)}")
            return True
        intacta = True
        try:
            self.probar_con_datos()
        finally:
            with self.paso("datos en B: devolver la copia"):
                for base in BASES:
                    try:
                        self.devolver(base)
                    except Exception as exc:  # noqa: BLE001 - se intenta la otra
                        intacta = False
                        self.fallo(f"datos en B, devolver {base}: {describir(exc)}")
            entidades.reiniciar_registro()
        return intacta

    # --- retiro del corte E2-01 -------------------------------------------------------

    def saldos(self) -> list:
        with self.conexion("cooperativa") as cursor:
            cursor.execute(
                "EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = 1"
            )
            return list(cursor.execute(_SALDOS).fetchone())

    def retiro_e201(self) -> bool:
        """False: la copia no volvió a su estado previo y no se puede revertir."""
        try:
            with self.paso("retiro E201: guardar la copia"):
                for base in BASES:
                    self.guardar(base)
        except Exception as exc:  # noqa: BLE001 - sin copia guardada no se escribe
            self.fallo(f"retiro E201: no se pudo guardar la copia: {describir(exc)}")
            return True
        intacta = True
        try:
            with self.paso("retiro E201: aplicar, comprobar y revertir"):
                self.probar_retiro_e201()
        except Exception as exc:  # noqa: BLE001 - la copia se devuelve igual
            self.fallo(f"retiro E201: {describir(exc)}")
        finally:
            with self.paso("retiro E201: devolver la copia"):
                for base in BASES:
                    try:
                        self.devolver(base)
                    except Exception as exc:  # noqa: BLE001 - se intenta la otra
                        intacta = False
                        self.fallo(f"retiro E201, devolver {base}: {describir(exc)}")
        return intacta

    def probar_retiro_e201(self) -> None:
        def guiones(sentido: str) -> None:
            orden = RETIRO_E201 if sentido == "up" else RETIRO_E201[::-1]
            for base, nombre in orden:
                carpeta = _BACKEND / "migrations" / base
                self.aplicar(base, carpeta / f"{nombre}.{sentido}.sql")

        # Una copia de una base que ya lo aplicó no trae el esquema
        con_esquema = (
            self.filas("cooperativa", "SELECT SCHEMA_ID(N'E201')")[0][0] is not None
        )
        antes = self.esquema("cooperativa")
        filas = self.particiones("cooperativa")
        con_datos = {t: n for t, n in filas.items() if t.startswith("E201.") and n}
        if con_esquema and not con_datos:
            self.aviso("retiro E201: la copia no trae filas del corte")
        saldos = self.saldos()
        # Dos veces: repetible
        guiones("up")
        guiones("up")
        if self.filas("cooperativa", "SELECT SCHEMA_ID(N'E201')")[0][0] is not None:
            self.fallo("retiro E201: el esquema sigue")
        quedan = self.filas(
            "cooperativa",
            "SELECT type FROM sys.database_principals WHERE name LIKE N'E201[_]%'",
        )
        if any(f[0] == "R" for f in quedan):
            self.fallo("retiro E201: quedan roles")
        elif quedan:
            # La migración no borra un usuario que es dueño de algo o tiene otro acceso
            self.aviso("retiro E201: queda un usuario E201_ con otros accesos")
        if self.saldos() != saldos:
            self.fallo("retiro E201: cambiaron los saldos o las líneas")
        despues = self.particiones("cooperativa")
        for tabla, n in filas.items():
            if not tabla.startswith("E201.") and despues.get(tabla) != n:
                self.fallo(f"retiro E201: {tabla} pasó de {n} a {despues.get(tabla)}")
        if con_datos:
            with self.conexion("cooperativa") as cursor:
                cursor.execute(
                    "EXEC sys.sp_set_session_context @key = N'IdEntidad', @value = 1"
                )
                archivadas = {
                    f"E201.{f[0]}": f[1]
                    for f in cursor.execute(
                        "SELECT Tabla, Filas FROM Contabilidad.EvidenciaCorteE201"
                    ).fetchall()
                }
            if archivadas != con_datos:
                self.fallo(
                    "retiro E201: la evidencia no cuadra con las filas del corte"
                )
        self.verificar("verificar --claves", verificar_multientidad.main, ["--claves"])
        self.verificar("verificar_aislamiento", verificar_aislamiento.main)
        if not con_esquema:
            self.aviso(
                "retiro E201: la copia ya lo trae aplicado; solo se ensaya la subida"
            )
            return
        guiones("down")
        guiones("down")
        for cambio in diferencias(
            sin_nombres_al_azar(antes),
            sin_nombres_al_azar(self.esquema("cooperativa")),
        ):
            self.fallo(f"retiro E201 down: {cambio}")
        guiones("up")

    def correr(self) -> None:
        """La prueba de fuga corre siempre; las reversiones finales, solo si lo previo
        terminó."""
        try:
            revertir = self.ensayar()
        except Exception as exc:  # noqa: BLE001 - la prueba de fuga corre igual
            self.fallo(f"interrumpido: {describir(exc)}")
            if not self.fase4_puesta:
                self.reponer_fase4()
            self.fugas()
            return
        intacta = self.datos_en_b()
        self.fugas()
        if intacta and self.retiro_e201():
            revertir()

    def ensayar(self) -> Callable[[], None]:
        """Subidas y comprobaciones. Devuelve las reversiones, para después de la fuga."""
        with self.paso("preparar y comprobar la fase 1"):
            self.preparar()
        with self.paso("estado de partida de la copia"):
            estados = {b: self.estado(b) for b in BASES}
        previas: list[DbName] = [b for b in BASES if estados[b][0]]
        nuevas: list[DbName] = [b for b in BASES if b not in previas]
        aisladas: list[DbName] = [b for b in BASES if estados[b][1]]
        if aisladas:
            with self.paso("retirar la fase 4 que trae la copia"):
                self.retirar_fase4(aisladas)
        inicial = {b: self.esquema(b) for b in BASES}
        filas = {b: self.particiones(b) for b in BASES}

        for base in previas:
            self.aviso(
                f"{base}: la copia ya trae las migraciones; no se ensaya su reversión"
            )
        sin_aplicar: dict[DbName, list[str]] = {
            b: nombres for b in previas if (nombres := self.pendientes(b))
        }
        with self.paso("migraciones: up"):
            self.migraciones("up")
        if nuevas:
            for sentido in ("down", "up"):
                with self.paso(f"migraciones: {sentido}"):
                    self.migraciones(sentido, nuevas)
        elif previas:
            with self.paso("migraciones: up repetido"):
                self.migraciones("up")
        # En una copia que ya trae las demás, las pendientes se bajan y vuelven a subir
        for sentido in ("down", "up") if sin_aplicar else ():
            with self.paso(f"migraciones pendientes: {sentido}"):
                self.migraciones(sentido, list(sin_aplicar), sin_aplicar)

        # Sin políticas, dbo ve todas las filas
        propias = {b: self.propias(b) for b in BASES}
        reales = {b: self.contar(b, propias[b], None) for b in BASES}
        por_entidad = {
            b: {
                e: self.contar(b, propias[b], None, donde=f" WHERE IdEntidad = {e}")
                for e in (1, 2)
            }
            for b in BASES
        }
        ajenas = [b for b in BASES if reales[b] != por_entidad[b][1]]
        for base in ajenas:
            self.aviso(
                f"{base}: la copia tiene filas de otra entidad; no se ensaya la reversión "
                "de la fase 3"
            )

        fase3 = self.trabajo / "fase3"
        with self.paso("fase 3: generar"):
            for base in BASES:
                if self.fase3_ya_aplicada(base):
                    self.aviso(
                        f"{base}: la copia ya trae la fase 3; no se ensaya su subida "
                        "ni su reversión"
                    )
            self.generar_fase3(fase3)
        sin_fase3 = {b: self.esquema(b) for b in BASES}
        # Lo que la copia ya traía no se revierte: su punto de comparación es este
        for base in previas:
            inicial[base] = sin_fase3[base]
        for vuelta, sentido in enumerate(("up",) if ajenas else ("up", "down", "up")):
            with self.paso(f"fase 3: {sentido}"):
                self.fase3(fase3, sentido)
            if sentido == "up":
                with self.paso(f"verificar --claves ({vuelta // 2 + 1})"):
                    self.verificar(
                        "verificar --claves", verificar_multientidad.main, ["--claves"]
                    )
            else:
                for base in BASES:
                    for cambio in diferencias(sin_fase3[base], self.esquema(base)):
                        self.fallo(f"fase 3 down, {base}: {cambio}")

        # Tres momentos para el respaldo: sin políticas (debe ir como en Azure), con las
        # políticas creadas y apagadas, y activas
        credenciales: dict[DbName, tuple[str, str]] = {}
        iniciales: dict[DbName, tuple[set[str], set[str]]] = {}
        for base in BASES:
            try:
                credenciales[base] = self.admin_de_la_copia(base)
                iniciales[base] = (self.permisos_de(base), self.efectivos(base))
                self.exportar_admin(base, credenciales[base], "sin políticas")
            except Exception as exc:  # noqa: BLE001 - que siga el resto
                self.fallo(f"respaldo {base} sin políticas: {describir(exc)}")
        fase4 = self.trabajo / "fase4"
        with self.paso("fase 4: generar y aplicar"):
            self.generar_fase4(fase4)
            self.fase4(fase4, "00_base.up.sql", "10_politica_*.up.sql", "20_rol.up.sql")
        for base, credencial in credenciales.items():
            try:
                nuevos = self.efectivos(base) - iniciales[base][1]
                print(
                    f"   {base} · {ADMIN} gana: {', '.join(sorted(nuevos)) or 'nada'}"
                )
                if nuevos:
                    self.fallo(f"{base}: {ADMIN} gana permisos efectivos")
                self.exportar_admin(base, credencial, "con políticas apagadas")
            except Exception as exc:  # noqa: BLE001 - que siga el resto
                self.fallo(f"respaldo {base} con políticas apagadas: {describir(exc)}")
        with self.paso("fase 4: activar"):
            self.fase4(fase4, "activar_*.sql")
            self.fase4_puesta = True
            self.verificar("verificar_aislamiento", verificar_aislamiento.main)
        posteriores: list[tuple[DbName, str]] = []
        with self.paso("migraciones posteriores a la fase 4"):
            for base, nombre, ya_aplicada in POSTERIORES:
                nueva = not self.filas(base, ya_aplicada)[0][0]
                carpeta_base = _BACKEND / "migrations" / base
                up = carpeta_base / f"{nombre}.up.sql"
                self.aplicar(base, up)
                if nueva:
                    posteriores.append((base, nombre))
                    self.aplicar(base, carpeta_base / f"{nombre}.down.sql")
                    self.aplicar(base, up)
            for base, nombre in IDA_Y_VUELTA:
                carpeta_base = _BACKEND / "migrations" / base
                for sentido in ("up", "down", "up"):
                    self.aplicar(base, carpeta_base / f"{nombre}.{sentido}.sql")
            for prueba in ("probar_lotes.sql", "probar_absorcion.sql"):
                self.aplicar(
                    "cooperativa", _BACKEND / "scripts/sql/multientidad" / prueba
                )
            self.verificar("verificar_aislamiento", verificar_aislamiento.main)
        with self.paso("fase 4: filas por contexto y usuario"):
            self.aislamiento(reales, por_entidad)
        with self.paso("fase 4: INSERT sin IdEntidad con contexto 2"):
            for base in BASES:
                self.insercion(base, por_entidad[base][1])
        for base, credencial in credenciales.items():
            try:
                with self.paso(f"{ADMIN} sin DDL en {base}"):
                    self.negaciones(base)
                self.respaldar(base, credencial)
            except Exception as exc:  # noqa: BLE001 - que sigan fuga y reversión
                self.fallo(f"respaldo {base}: {describir(exc)}")

        def revertir() -> None:
            with self.paso("migraciones posteriores a la fase 4: down"):
                for base, nombre in posteriores[::-1]:
                    carpeta_base = _BACKEND / "migrations" / base
                    self.aplicar(base, carpeta_base / f"{nombre}.down.sql")
            with self.paso("fase 4: desactivar y bajar"):
                self.fase4(
                    fase4,
                    "desactivar_*.sql",
                    "10_politica_*.down.sql",
                    "20_rol.down.sql",
                    "00_base.down.sql",
                )
            if not ajenas:
                with self.paso("fase 3: down"):
                    self.fase3(fase3, "down")
            if nuevas and not ajenas:
                with self.paso("migraciones: down"):
                    self.migraciones("down", nuevas)
            for base, (permisos, _) in iniciales.items():
                if self.permisos_de(base) != permisos:
                    self.fallo(f"reversión completa, {base}: permisos de {ADMIN}")
            for base in BASES:
                if not ajenas:
                    for cambio in diferencias(inicial[base], self.esquema(base)):
                        self.fallo(f"reversión completa, {base}: {cambio}")
                despues = self.particiones(base)
                quedan = sin_aplicar.get(base, [])
                for cambio in filas_distintas(filas[base], despues, quedan):
                    self.fallo(f"{base}: {cambio}")

        return revertir

    def resumen(self) -> str:
        return "\n".join(
            [
                "### Ensayo multientidad: "
                + ("CON FALLOS" if self.fallos else "correcto"),
                "",
                "| Paso | Segundos |",
                "|---|---|",
                *(f"| {paso} | {segundos:.1f} |" for paso, segundos in self.tiempos),
                "",
                *(f"- FALLO {f}" for f in self.fallos),
                *(f"- aviso {a}" for a in self.avisos),
                "",
            ]
        )


def main() -> int:
    # Las bibliotecas registran errores con su texto completo
    logging.disable(logging.CRITICAL)
    # Sin pool de ODBC: una conexión cerrada no conserva usuario ni contexto
    pyodbc.pooling = False
    ensayo = None
    try:
        ajustes = get_settings()
        exigir_desechable(
            [getattr(ajustes, f"{b}_db_server") for b in BASES],
            [getattr(ajustes, f"{b}_db_name") for b in BASES],
        )
        with tempfile.TemporaryDirectory() as trabajo:
            ensayo = Ensayo(Path(trabajo))
            ensayo.correr()
    except Exception as exc:  # noqa: BLE001 - la traza podría publicar datos
        texto = f"interrumpido: {describir(exc)}"
        if ensayo is None:
            print(texto)
            return 1
        ensayo.fallo(texto)
    resumen = ensayo.resumen()
    print(resumen)
    if ruta := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(ruta, "a", encoding="utf-8") as destino:
            destino.write(resumen)
    return 1 if ensayo.fallos else 0


if __name__ == "__main__":
    sys.exit(main())
