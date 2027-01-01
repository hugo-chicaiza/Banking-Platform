"""Cooperativa A contra datos de B por HTTP, sobre SQL Server real (AIS-I09.1).

La aplicación, sus consultas y las políticas de fila son las reales; solo se simula
WorkOS y no hay red. Pide cada ruta `entidad` como A con identificadores de filas de B
y falla si una respuesta trae la marca de B o si cambia alguna fila de B. SOLO contra
bases `*_desechable` locales, después de `scripts.datos_sinteticos`. No imprime datos.

    python -m scripts.probar_fuga_api
"""

import logging
import os
import sys
import traceback
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import (
    Connection,
    column,
    func,
    literal,
    literal_column,
    select,
    table,
    text,
    union_all,
)

from app.core.api.rate_limit import contador
from app.core.config.settings import get_settings
from app.core.csv import exportacion as csv
from app.core.database import entidad, mongo
from app.core.database.db import get_engine
from app.core.security import auth, modulos
from app.core.security.permisos import PERMISOS
from app.main import app
from app.modules.aprobaciones import identidad
from app.modules.auth import personal
from app.modules.seguridad import service as seguridad_service
from scripts import datos_sinteticos
from scripts.peticiones_openapi import normal, peticion

A = datos_sinteticos.ENTIDAD_A
B = int(os.environ.get("ENSAYO_ID_ENTIDAD_B", str(datos_sinteticos.ENTIDAD_B)))
if not 2 <= B <= 32767:
    raise ValueError("ENSAYO_ID_ENTIDAD_B fuera del rango permitido.")
BASES = ("cooperativa", "seguridad")
INVENTARIO = Path(__file__).parents[1] / "tests" / "unit" / "rutas_inventario.txt"
# Solo las filas sintéticas de B llevan estos textos
MARCAS = tuple(
    m.encode()
    for m in (
        f"Prueba Entidad {B}",
        f"PRUEBA ENTIDAD {B}",
        f".e{B}@ejemplo.invalid",
        datos_sinteticos.NOMBRE_B,
        datos_sinteticos.RUC_B,
    )
)
_PERMISOS = [
    *PERMISOS,
    csv.PERMISO_EXPORTAR,
    "cuentas-ver-numero",
    "trx-reversar",
    "seg:directorio:solicitar",
    "seg:directorio:sincronizar",
    # CRE-01 lo exige y la matriz de permisos.py aún no lo reparte (#996)
    "cre-exportar",
]
_PROPIAS = text(
    """SELECT s.name, t.name FROM sys.tables t
       JOIN sys.schemas s ON s.schema_id = t.schema_id
       JOIN sys.columns c ON c.object_id = t.object_id AND c.name = 'IdEntidad'
       ORDER BY s.name, t.name"""
)
# Columnas que pueden nombrar un recurso: la identidad de la tabla primero
_COLUMNAS = text(
    """SELECT s.name, t.name, c.name FROM sys.columns c
       JOIN sys.tables t ON t.object_id = c.object_id
       JOIN sys.schemas s ON s.schema_id = t.schema_id
       JOIN sys.columns e ON e.object_id = t.object_id AND e.name = 'IdEntidad'
       WHERE REPLACE(c.name, '_', '') = :nombre
       ORDER BY c.is_identity DESC, s.name, t.name"""
)


# Parámetros de ruta cuyo nombre no es el de la columna que identifican
_COLUMNA = {
    "idaut": "idcuentaautorizado",
    "idbien": "idgarantebien",
    "idemail": "idclienteemail",
    "idlimite": "idlimiteoperacion",
    "idprogramacion": "idproductocanalcupo",
    "idret": "idretencion",
    "idsub": "idsubproducto",
    "idtutor": "idcliente",
    "idvalor": "idparametrovalor",
}


def _en(id_entidad: int):
    registrada = next(e for e in entidad.registro() if e.id == id_entidad)
    return entidad.en_entidad(registrada)


def _exigir_desechable() -> None:
    ajustes = get_settings()
    nombres = (ajustes.cooperativa_db_name, ajustes.seguridad_db_name)
    servidores = (ajustes.cooperativa_db_server, ajustes.seguridad_db_server)
    if not all(n.endswith("_desechable") for n in nombres) or any(
        s.split(",")[0].strip().lower() not in ("localhost", "127.0.0.1")
        for s in servidores
    ):
        raise SystemExit("Negado: solo bases locales *_desechable.")


def huellas_en(conn: Connection, de: int = B) -> dict[str, tuple[int, int]]:
    """Filas y suma de control por tabla propia, leídas por una conexión que ya está en
    esa cooperativa. Una sola consulta: son cientos de tablas."""
    ramas = []
    for esquema, tabla in conn.execute(_PROPIAS).all():
        filas = table(tabla, column("IdEntidad"), schema=esquema)
        ramas.append(
            select(
                literal(f"{esquema}.{tabla}"),
                func.count_big(literal_column("*")),
                func.checksum_agg(func.binary_checksum(literal_column("*"))),
            )
            .select_from(filas)
            .where(filas.c.IdEntidad == literal_column(str(int(de))))
        )
    return {
        nombre: (total, suma or 0)
        for nombre, total, suma in conn.execute(union_all(*ramas)).all()
    }


def huellas(de: int = B) -> dict[str, tuple[int, int]]:
    """Filas y suma de control de una cooperativa en cada tabla propia."""
    resultado = {}
    for base in BASES:
        with _en(de), get_engine(base).connect() as conn:  # pyright: ignore[reportArgumentType]
            for nombre, huella in huellas_en(conn, de).items():
                resultado[f"{base}:{nombre}"] = huella
    return resultado


def muestra(nombre: str) -> Any:
    """Un valor de esa columna en una fila de B; None si no hay."""
    for base in BASES:
        with _en(B), get_engine(base).connect() as conn:  # pyright: ignore[reportArgumentType]
            for esquema, tabla, columna in conn.execute(
                _COLUMNAS, {"nombre": nombre}
            ).all():
                filas = table(
                    tabla, column("IdEntidad"), column(columna), schema=esquema
                )
                buscada = filas.c[columna]
                valor = conn.execute(
                    select(buscada)
                    .where(filas.c.IdEntidad == B, buscada.is_not(None))
                    .limit(1)
                ).scalar()
                if valor is not None:
                    return valor if isinstance(valor, int) else str(valor).strip()
    return None


def _organizaciones() -> dict[int, str]:
    """La de cada cooperativa en el registro; a la que no tiene se le pone una."""
    for id_entidad in (A, B):
        with get_engine("seguridad").begin() as conn:
            conn.execute(
                text(
                    "UPDATE Organizacion.Entidad SET IdOrganizacionWorkOS = :o "
                    "WHERE IdEntidad = :e AND IdOrganizacionWorkOS IS NULL"
                ),
                {"o": f"org_ensayo_{id_entidad}", "e": id_entidad},
            )
    entidad.reiniciar_registro()
    return {
        e.id: e.organizacion
        for e in entidad.registro()
        if e.id in (A, B) and e.organizacion
    }


def simular_workos(usuario: int) -> None:
    """La cookie es la organización; roles y permisos, todos. Sin red."""
    roles = list(auth.ROLES)

    def sesion(organizacion: str) -> SimpleNamespace:
        datos = SimpleNamespace(
            user=SimpleNamespace(
                id="user_ensayo",
                first_name="Operador",
                last_name="Ensayo",
                email="ensayo@ejemplo.invalid",
            ),
            session_id=f"sesion_{organizacion}",
            organization_id=organizacion,
            roles=roles,
            role=None,
            permissions=_PERMISOS,
        )
        return SimpleNamespace(authenticate=lambda: datos)

    class Identidad:
        def __init__(self) -> None:
            self.user_management = self.authorization = self

        def list_organization_memberships(self, **_: Any) -> list[SimpleNamespace]:
            return [SimpleNamespace(roles=[{"slug": r} for r in roles], role=None)]

        def get_organization_role(self, *_: Any) -> SimpleNamespace:
            return SimpleNamespace(permissions=_PERMISOS)

        # Catálogo y roles vacíos: sin esto, /seguridad pide la clave real y da 500
        def list_permissions(self, **_: Any) -> SimpleNamespace:
            return SimpleNamespace(data=[], list_metadata=SimpleNamespace(after=None))

        def list_organization_roles(self, *_: Any) -> SimpleNamespace:
            return SimpleNamespace(data=[])

    def sin_red(*_: Any, **__: Any) -> Any:
        raise httpx.ConnectError("sin red en el ensayo")

    def matriz(*_: Any) -> str:
        with get_engine("cooperativa").connect() as conn:
            return str(
                conn.execute(
                    text(
                        "SELECT TOP 1 IdAgencia FROM Organizacion.Agencia "
                        "WHERE IdEntidad = :e AND TipoAgencia = 'Matriz'"
                    ),
                    {"e": entidad.id_actual()},
                ).scalar_one()
            ).strip()

    def interno(*_: Any, **__: Any) -> int:
        """El usuario `sys` de la cooperativa en curso: cada una tiene el suyo."""
        with get_engine("seguridad").connect() as conn:
            propio = conn.execute(
                text(
                    "SELECT UsuarioID FROM Organizacion.Usuarios "
                    "WHERE IdEntidad = :e AND KeyUsuario = 'sys'"
                ),
                {"e": entidad.id_actual()},
            ).scalar()
        return int(propio or usuario)

    def cookie(request: Request) -> str | None:
        return request.headers.get("X-Organizacion-Prueba")

    cargar = SimpleNamespace(
        load_sealed_session=lambda sealed_session, cookie_password: sesion(
            sealed_session
        )
    )
    httpx.HTTPTransport.handle_request = sin_red
    httpx.AsyncHTTPTransport.handle_async_request = sin_red
    mongo._cliente = sin_red
    auth.get_workos = lambda: SimpleNamespace(user_management=cargar)
    auth.get_cookie_password = lambda: "x"
    auth._no_revocada = lambda valida: valida
    auth.verificar_origen = lambda _: None
    auth._id_interno_db = interno
    auth._agencia_operativa_db = matriz
    auth._agencias_permitidas_db = lambda *a: (matriz(),)
    identidad.get_workos = Identidad
    seguridad_service.get_workos = Identidad
    # La acreditación personal depende de un ingreso real en WorkOS
    personal.verificar = lambda *_: True
    # Las dos cooperativas del ensayo, con todos los módulos contratados
    modulos.de_entidad = lambda _: tuple(m.codigo for m in modulos.CATALOGO)
    app.dependency_overrides[auth._cookie] = cookie


def rutas() -> list[str]:
    return [
        linea.removeprefix("entidad ")
        for linea in INVENTARIO.read_text(encoding="utf-8").splitlines()
        # Los terminales ATM usan otra credencial
        if linea.startswith("entidad ") and " /api/v1/atm/" not in linea
    ]


def trae_marca(contenido: bytes) -> bool:
    return any(marca in contenido for marca in MARCAS)


def preparar() -> Callable[..., httpx.Response]:
    """La aplicación con WorkOS simulado. Devuelve cómo pedir una ruta como A o B."""
    _exigir_desechable()
    logging.disable(logging.CRITICAL)
    organizaciones = _organizaciones()
    simular_workos(datos_sinteticos.actor_sistema())
    cliente = TestClient(
        app, base_url="https://testserver", raise_server_exceptions=False
    )

    def pedir(e: int, metodo: str, camino: str, **datos: Any) -> httpx.Response:
        contador.reiniciar()
        cabeceras = {**datos.pop("headers", {})}
        cabeceras["X-Organizacion-Prueba"] = organizaciones[e]
        return cliente.request(metodo, f"/api/v1{camino}", headers=cabeceras, **datos)

    return pedir


def _correr() -> int:
    pedir = preparar()
    spec = app.openapi()
    lista = rutas()
    nombres = {
        normal(p["name"])
        for ruta in lista
        for p in spec["paths"]
        .get(ruta.split(" ", 1)[1], {})
        .get(ruta.split(" ", 1)[0].lower(), {})
        .get("parameters", [])
        if p["in"] == "path"
    }
    valores = {n: v for n in nombres if (v := muestra(_COLUMNA.get(n, n))) is not None}
    socio = muestra("idcliente")
    if socio is None:
        print("fallo: B no tiene socios; ejecute antes scripts.datos_sinteticos")
        return 1
    valores["idcliente"] = socio
    fallos: list[str] = []
    # Control: la ruta que B usa para ver lo suyo sí trae la marca
    propia = pedir(B, "GET", f"/clientes/{socio}")
    if propia.status_code != 200 or not trae_marca(propia.content):
        codigo = propia.json().get("code") if propia.status_code >= 400 else "sin marca"
        fallos.append(
            f"control: B no ve su propio socio (estado {propia.status_code}, {codigo})"
        )

    antes = huellas()
    estados: Counter[int] = Counter()
    errores: list[str] = []
    for ruta in lista:
        metodo = ruta.split(" ", 1)[0]
        datos = peticion(spec, ruta, 2_000_000_000, valores)
        respuesta = pedir(A, metodo, datos.pop("camino"), **datos)
        estados[respuesta.status_code // 100] += 1
        if respuesta.status_code >= 500:
            errores.append(f"{ruta} ({respuesta.status_code})")
        if trae_marca(respuesta.content):
            fallos.append(f"{ruta}: la respuesta trae datos de B")
    despues = huellas()
    fallos += [
        f"{tabla}: cambiaron filas de B"
        for tabla in sorted(antes.keys() | despues.keys())
        if antes.get(tabla) != despues.get(tabla)
    ]

    print(
        f"rutas pedidas por A: {len(lista)}; con éxito {estados[2]}, "
        f"rechazadas {estados[4]}, con error {estados[5]}; "
        f"recursos de B usados: {len(valores)}"
    )
    for linea in errores:
        print(f"aviso: {linea}")
    for linea in fallos:
        print(f"fallo: {linea}")
    return 1 if fallos else 0


def main() -> int:
    try:
        return _correr()
    except Exception as exc:  # noqa: BLE001 - el log es público: ni texto ni valores
        lugar = traceback.extract_tb(exc.__traceback__)[-1]
        print(
            f"fallo: interrumpido, {type(exc).__name__} en "
            f"{Path(lugar.filename).name}:{lugar.lineno}"
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
