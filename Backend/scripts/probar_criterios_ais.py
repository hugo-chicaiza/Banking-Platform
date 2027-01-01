"""Criterios de AIS que piden dos cooperativas con datos, sobre SQL Server real.

La aplicación, sus consultas y las políticas de fila son las reales; solo se simula
WorkOS y no hay red. SOLO contra bases `*_desechable` locales, después de
`scripts.datos_sinteticos`. No imprime datos.

    python -m scripts.probar_criterios_ais

Falla si una cooperativa lee o cambia algo de la otra. Lo que la copia no deja
comprobar sale como aviso. La copia trae datos de A; la B es toda sintética: por eso
un saldo o una cadena de A que ya venga mal se avisa y uno de B es un fallo. En los
reportes, cualquier respuesta distinta de 200 o balance descuadrado es un fallo.
"""

import asyncio
import base64
import csv
import hashlib
import io
import json
import secrets
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, HTTPException
from pydantic import SecretStr
from pypdf import PdfReader
from sqlalchemy import column, func, insert, select, table, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config.settings import get_settings
from app.core.database import entidad
from app.core.database.db import get_engine
from app.core.security import audit
from app.core.security.pin_version import version_desde_fecha
from app.core.tareas import planificador, registro
from app.core.tareas.catalogo import GLOBALES
from app.core.tareas.ejecutor import Conteo, Tarea, TareaRechazada
from app.main import app
from app.modules.aprobaciones import tareas as aprobaciones
from app.modules.atm import session as sesion_atm
from app.modules.atm import terminales_repository
from app.modules.atm.schemas import CuentaATM
from app.modules.atm.service import AccesoATMValidado
from app.modules.auditoria import integridad
from app.modules.auth import eventos_proveedor
from app.modules.contabilidad import cierre_diario_repository as diario
from app.modules.contabilidad import cierre_mensual, verificacion_saldos
from app.modules.contabilidad import cierre_mensual_repository as mensual
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.service import obtener_fecha_contable_actual
from app.modules.parametros import general
from app.modules.parametros.service import hoy
from app.modules.transacciones.numeracion import bloquear_numeracion
from scripts import conciliar_entidades, datos_sinteticos, probar_objetos_sql
from scripts.datos_entidad import ErrorDatos, describir
from scripts.probar_fuga_api import (
    MARCAS,
    A,
    B,
    _en,
    huellas,
    preparar,
    trae_marca,
)

Pedir = Callable[..., httpx.Response]
ESPERA_AVISOS_S = 120
# Lo que un cierre o un depósito pueden tocar
_NEGOCIO = ("Contabilidad.", "Caja.", "Boveda.", "Cuentas.", "Transacciones.")

_CUENTA = table(
    "Cuenta",
    column("IdEntidad"),
    column("IdCuenta"),
    column("NumeroCuenta"),
    column("Saldo"),
    schema="Cuentas",
)
_TRANSACCION = table(
    "Transaccion",
    column("IdEntidad"),
    column("IdTransaccion"),
    column("ClaveIdempotencia"),
    schema="Transacciones",
)
_ASIENTO = table(
    "AsientoContable",
    column("IdEntidad"),
    column("IdAsientoContable"),
    column("FechaAsiento"),
    schema="Contabilidad",
)


def asegurar_operador_de_b() -> None:
    """Los datos sintéticos no traen usuarios de B y los reportes exigen que quien
    consulta exista en su cooperativa: se le copia el `sys` de A en su matriz."""
    columnas = text(
        "SELECT name FROM sys.columns WHERE object_id = "
        "OBJECT_ID(N'Organizacion.Usuarios') AND is_identity = 0 "
        "AND is_computed = 0 AND system_type_id <> 189 AND generated_always_type = 0"
    )
    propio = text(
        "SELECT * FROM Organizacion.Usuarios "
        "WHERE IdEntidad = :e AND KeyUsuario = 'sys'"
    )
    with _en(A), get_engine("seguridad").connect() as conn:
        nombres = list(conn.execute(columnas).scalars())
        origen = dict(conn.execute(propio, {"e": A}).mappings().one())
    with _en(B), get_engine("cooperativa").connect() as conn:
        matriz = conn.execute(
            text(
                "SELECT TOP 1 IdAgencia FROM Organizacion.Agencia "
                "WHERE IdEntidad = :e AND TipoAgencia = 'Matriz'"
            ),
            {"e": B},
        ).scalar_one()
    with _en(B), get_engine("seguridad").begin() as conn:
        if conn.execute(propio, {"e": B}).first() is not None:
            return
        fila = {n: origen[n] for n in nombres} | {"IdEntidad": B}
        if "AgenciaID" in fila:
            fila["AgenciaID"] = matriz
        usuarios = table("Usuarios", *(column(n) for n in fila), schema="Organizacion")
        conn.execute(insert(usuarios).values(**fila))


class Informe:
    def __init__(self) -> None:
        self.fallos = 0

    def ok(self, issue: int, texto: str) -> None:
        print(f"criterio #{issue}: {texto}", flush=True)

    def aviso(self, issue: int, texto: str) -> None:
        print(f"aviso: #{issue} sin comprobar, {texto}", flush=True)

    def fallo(self, issue: int, texto: str) -> None:
        self.fallos += 1
        print(f"fallo: #{issue} {texto}", flush=True)


def _codigo(respuesta: httpx.Response) -> str:
    """Estado y código de negocio; nunca el mensaje."""
    try:
        codigo = respuesta.json().get("code")
    except ValueError:
        codigo = None
    return f"estado {respuesta.status_code} {codigo or ''}".strip()


def _negocio(de: int) -> dict[str, tuple[int, int]]:
    return {
        tabla: huella
        for tabla, huella in huellas(de).items()
        if tabla.split(":", 1)[1].startswith(_NEGOCIO)
    }


def _cambiadas(antes: dict, despues: dict) -> list[str]:
    return sorted(
        t for t in antes.keys() | despues.keys() if antes.get(t) != despues.get(t)
    )


def _esperar_avisos(de: int) -> None:
    """Los avisos de una operación se envían en otro hilo tras confirmarla: hasta que
    terminen, sus filas siguen cambiando sin que nadie más las toque."""
    consulta = text(
        "SELECT COUNT(*) FROM Notificaciones.Envio WHERE IdEntidad = :e "
        "AND (Estado = 'EnCurso' OR (Estado = 'Pendiente' "
        "AND ProximoUtc <= DATEADD(second, 20, SYSUTCDATETIME())))"
    )
    limite = time.monotonic() + ESPERA_AVISOS_S
    while time.monotonic() < limite:
        with _en(de), get_engine("cooperativa").connect() as conn:
            if not conn.execute(consulta, {"e": de}).scalar_one():
                return
        time.sleep(0.5)
    raise TimeoutError("avisos sin despachar")


def _una_cuenta(de: int) -> tuple[int, int]:
    """(cuenta, transacción) sintéticas de una cooperativa."""
    with _en(de), get_engine("cooperativa").connect() as conn:
        transaccion = conn.execute(
            select(_TRANSACCION.c.IdTransaccion)
            .where(
                _TRANSACCION.c.IdEntidad == de,
                _TRANSACCION.c.ClaveIdempotencia.like(f"sint:e{de}:s01:%"),
            )
            .order_by(_TRANSACCION.c.IdTransaccion)
        ).scalar()
        cuenta = conn.execute(
            text(
                "SELECT TOP 1 IdCuenta FROM Cuentas.MovimientoTransaccion "
                "WHERE IdTransaccion = :t"
            ),
            {"t": transaccion},
        ).scalar_one()
    if transaccion is None:
        raise LookupError("sin transacción sintética")
    return int(cuenta), int(transaccion)


def _saldo(de: int, cuenta: int) -> Decimal:
    with _en(de), get_engine("cooperativa").connect() as conn:
        return Decimal(
            conn.execute(
                select(_CUENTA.c.Saldo).where(_CUENTA.c.IdCuenta == cuenta)
            ).scalar_one()
        )


def _depositar(de: int, cuenta: int, clave: str) -> bool:
    actor = datos_sinteticos.actor_sistema()
    with _en(de), get_engine("cooperativa").connect() as conn:
        agencia = datos_sinteticos._agencia(conn, de)
        conn.commit()
        return datos_sinteticos.registrar_movimiento(
            conn,
            datos_sinteticos.Movimiento(clave, "Deposito", "C", Decimal("7.00")),
            cuenta,
            agencia,
            actor,
        )


def depositos(pedir: Pedir, informe: Informe) -> None:
    """#995: depositar en A no cambia B; lo de B no se abre desde A."""
    propia, _ = _una_cuenta(A)
    ajena, transaccion = _una_cuenta(B)
    antes, saldo = huellas(B), _saldo(A, propia)
    _depositar(A, propia, f"sint:e{A}:criterio:1")
    if _saldo(A, propia) != saldo + Decimal("7.00"):
        informe.fallo(995, "el depósito de control en A no cambió su saldo")
    if tablas := _cambiadas(antes, huellas(B)):
        informe.fallo(995, f"depositar en A cambió {', '.join(tablas[:10])} de B")
    for camino in (f"/cuentas/{ajena}", f"/transacciones/{transaccion}"):
        nombre = camino.rsplit("/", 1)[0]
        suya = pedir(B, "GET", camino)
        desde_a = pedir(A, "GET", camino)
        if suya.status_code != 200:
            informe.aviso(995, f"B no abre {nombre} propio: {_codigo(suya)}")
        elif desde_a.status_code != 404:
            informe.fallo(995, f"A pide {nombre} de B y obtiene {_codigo(desde_a)}")
        else:
            informe.ok(995, f"{nombre} de B responde 404 desde A")
    informe.ok(995, "depositar en A no cambió saldos ni filas de B")


def paralelo(informe: Informe) -> None:
    """#997: con la numeración de A retenida, B opera y usa la misma clave."""
    clave = "sint:criterio:paralelo"
    propia, _ = _una_cuenta(A)
    ajena, _ = _una_cuenta(B)
    if not _depositar(A, propia, clave):
        informe.aviso(997, "la clave de control ya existía en A")
        return
    with _en(A), get_engine("cooperativa").connect() as conn:
        if not bloquear_numeracion(conn):
            informe.aviso(997, "no se pudo retener la numeración de A")
            return
        try:
            nuevo = _depositar(B, ajena, clave)
        finally:
            conn.rollback()
    if nuevo:
        informe.ok(997, "B opera con la numeración de A retenida y repite su clave")
    else:
        informe.fallo(997, "la clave de A impide a B registrar la suya")


def creditos(informe: Informe) -> None:
    """#996: las dos tienen un crédito desembolsado."""
    actor = datos_sinteticos.actor_sistema()
    for de in (A, B):
        quien = "A" if de == A else "B"
        try:
            with _en(de), get_engine("cooperativa").connect() as conn:
                datos_sinteticos.asegurar_credito(conn, de, actor)
        except ErrorDatos as exc:
            informe.fallo(996, f"{quien} sin crédito sintético: {exc}")
        except HTTPException as exc:
            codigo = exc.detail["code"]  # pyright: ignore[reportArgumentType]
            informe.fallo(996, f"{quien} sin crédito sintético: {codigo}")
        except SQLAlchemyError as exc:
            informe.fallo(996, f"crédito sintético de {quien}: {describir(exc)}")
        else:
            informe.ok(996, f"{quien} tiene un crédito desembolsado")


_DEBITO_DE_CARTERA = text("""
    SELECT TOP 1 m.IdCuentaContable,m.IdAsientoContable
    FROM Credito.CreditoDesembolso d
    JOIN Contabilidad.MovimientosContables m
      ON m.IdTransaccion=d.IdTransaccionDesembolso AND m.IdEntidad=d.IdEntidad
    WHERE d.IdEntidad=:e AND m.TipoMovimiento='DEBITO'
    ORDER BY d.IdDesembolso DESC
""")


def mayor(pedir: Pedir, informe: Informe) -> None:
    """#996: el mayor de la cartera de cada una; la otra no ve sus líneas."""
    for de, otra in ((A, B), (B, A)):
        quien = "A" if de == A else "B"
        with _en(de), get_engine("cooperativa").connect() as conn:
            linea = conn.execute(_DEBITO_DE_CARTERA, {"e": de}).first()
        if linea is None:
            informe.fallo(996, f"{quien} no tiene desembolso que ver en el mayor")
            continue
        cuenta, asiento = linea
        with _en(de), get_engine("cooperativa").connect() as conn:
            fecha = conn.execute(
                select(_ASIENTO.c.FechaAsiento).where(
                    _ASIENTO.c.IdAsientoContable == asiento
                )
            ).scalar_one()
        camino = f"/contabilidad/cuentas-contables/{cuenta}/mayor"
        rango = {"fechaDesde": str(fecha)[:10], "fechaHasta": str(fecha)[:10]}
        suyo = pedir(de, "GET", camino, params={**rango, "pageSize": 100})
        ajeno = pedir(otra, "GET", camino, params={**rango, "pageSize": 100})
        if suyo.status_code != 200:
            informe.fallo(996, f"mayor de {quien}: {_codigo(suyo)}")
            continue
        vistos = {m["idAsientoContable"] for m in suyo.json()["movimientos"]}
        if asiento not in vistos:
            informe.fallo(996, f"el mayor de {quien} no trae su desembolso")
        elif ajeno.status_code == 200 and asiento in {
            m["idAsientoContable"] for m in ajeno.json()["movimientos"]
        }:
            informe.fallo(996, f"el mayor de {quien} se ve desde la otra")
        elif ajeno.status_code not in (200, 404):
            informe.fallo(996, f"mayor de {quien} desde la otra: {_codigo(ajeno)}")
        else:
            informe.ok(996, f"el mayor de {quien} trae su desembolso y solo ella")


def cartera(pedir: Pedir, informe: Informe) -> None:
    """#996: el reporte de cartera lista los créditos propios y ninguno ajeno."""
    creditos_de: dict[int, set[str]] = {}
    for de in (A, B):
        with _en(de), get_engine("cooperativa").connect() as conn:
            creditos_de[de] = set(
                conn.execute(
                    text(
                        "SELECT NumeroCredito FROM Credito.Credito WHERE IdEntidad=:e"
                    ),
                    {"e": de},
                ).scalars()
            )
    for de, otra in ((A, B), (B, A)):
        quien = "A" if de == A else "B"
        pendiente = pedir(de, "GET", "/contabilidad/cierres-diarios/pendiente")
        corte = (
            pendiente.json().get("ultimoCerrado")
            if pendiente.status_code == 200
            else None
        )
        if not corte:
            informe.fallo(996, f"cartera de {quien}: no tiene un día cerrado")
            continue
        vista = pedir(
            de,
            "POST",
            "/reportes/CRE-01/vista",
            json={"filtros": {"corte": corte}, "pageSize": 100},
        )
        if vista.status_code != 200:
            informe.fallo(996, f"cartera de {quien}: {_codigo(vista)}")
            continue
        listados = {f["credito"] for f in vista.json()["items"] if f.get("credito")}
        if listados & creditos_de[otra]:
            informe.fallo(996, f"la cartera de {quien} trae créditos de la otra")
        elif not listados & creditos_de[de]:
            informe.fallo(996, f"la cartera de {quien} al corte no lista créditos")
        else:
            informe.ok(996, f"la cartera de {quien} lista solo créditos propios")
        archivo = pedir(
            de,
            "POST",
            "/reportes/CRE-01/exportacion",
            params={"formato": "PDF"},
            json={"filtros": {"corte": corte}},
        )
        if archivo.status_code != 200:
            informe.fallo(996, f"cartera PDF de {quien}: {_codigo(archivo)}")
            continue
        celdas = _columna_pdf(archivo.content, "Crédito", "Detalle", "Asesor")
        # números de crédito de la copia de pruebas: se pueden imprimir
        sobran, faltan = celdas - creditos_de[de], listados - celdas
        if sobran or faltan:
            informe.fallo(
                996,
                f"cartera PDF de {quien}: sobran {sorted(sobran)}, "
                f"faltan {sorted(faltan)}",
            )
        else:
            informe.ok(996, f"la cartera PDF de {quien} lista solo créditos propios")


_MOVIMIENTOS = text(
    "SELECT COUNT(*), "
    "ISNULL(SUM(CASE WHEN m.TipoMovimiento = 'DEBITO' THEN m.Monto END), 0), "
    "ISNULL(SUM(CASE WHEN m.TipoMovimiento = 'CREDITO' THEN m.Monto END), 0) "
    "FROM Contabilidad.MovimientosContables AS m "
    "JOIN Contabilidad.AsientoContable AS a "
    "ON a.IdAsientoContable = m.IdAsientoContable AND a.IdEntidad = m.IdEntidad "
    "WHERE m.IdEntidad = :e AND a.Estado IN ('CONTABILIZADO', 'REVERSADO') "
    "AND a.FechaAsiento BETWEEN :desde AND :hasta "
    "AND (:cuenta IS NULL OR m.IdCuentaContable = :cuenta)"
)


def _movimientos(
    de: int, rango: dict[str, str], cuenta: int | None = None
) -> tuple[int, Decimal, Decimal]:
    """(líneas, débitos, créditos) que la base guarda de una cooperativa."""
    with _en(de), get_engine("cooperativa").connect() as conn:
        lineas, debitos, creditos = conn.execute(
            _MOVIMIENTOS,
            {
                "e": de,
                "desde": rango["fechaDesde"],
                "hasta": rango["fechaHasta"],
                "cuenta": cuenta,
            },
        ).one()
    return int(lineas), Decimal(debitos), Decimal(creditos)


def reportes(pedir: Pedir, informe: Informe) -> None:
    """#996: balance, asientos y exportación de cada una, sin filas de la otra."""
    with _en(B), get_engine("cooperativa").connect() as conn:
        de_b = set(
            conn.execute(
                select(_ASIENTO.c.IdAsientoContable).where(_ASIENTO.c.IdEntidad == B)
            ).scalars()
        )
        desde, hasta = conn.execute(
            select(
                func.min(_ASIENTO.c.FechaAsiento), func.max(_ASIENTO.c.FechaAsiento)
            ).where(_ASIENTO.c.IdEntidad == B)
        ).one()
    if desde is None or hasta is None:
        informe.fallo(996, "B no tiene asientos para comprobar sus reportes")
        return
    # El registro puede usar el siguiente día contable después del corte.
    rango = {"fechaDesde": desde.isoformat(), "fechaHasta": hasta.isoformat()}
    for de in (A, B):
        quien = "A" if de == A else "B"
        balance = pedir(de, "GET", "/contabilidad/balance-comprobacion", params=rango)
        lista = pedir(
            de, "GET", "/contabilidad/asientos", params={**rango, "pageSize": 100}
        )
        archivo = pedir(
            de,
            "GET",
            "/contabilidad/asientos/export",
            params={**rango, "formato": "csv"},
        )
        respuestas = (("balance", balance), ("asientos", lista), ("export", archivo))
        for nombre, respuesta in respuestas:
            if respuesta.status_code != 200:
                informe.fallo(996, f"{nombre} de {quien}: {_codigo(respuesta)}")
            elif de == A and trae_marca(respuesta.content):
                informe.fallo(996, f"{nombre} de A trae datos de B")
        if balance.status_code == 200:
            totales = balance.json()["totales"]
            cuadra = totales["cuadra"] and totales["debitos"] == totales["creditos"]
            if cuadra and Decimal(str(totales["debitos"])) > 0:
                informe.ok(996, f"el balance de {quien} cuadra")
            else:
                informe.fallo(996, f"el balance de {quien} no cuadra o está vacío")
            _, debitos, creditos = _movimientos(de, rango)
            if (
                Decimal(str(totales["debitos"])) == debitos
                and Decimal(str(totales["creditos"])) == creditos
            ):
                informe.ok(996, f"el balance de {quien} suma sus movimientos")
            else:
                informe.fallo(996, f"el balance de {quien} no suma sus movimientos")
        if lista.status_code == 200 and de == A:
            vistos = {a.get("idAsiento") for a in lista.json()["items"]}
            if vistos & de_b:
                informe.fallo(996, "la lista de asientos de A trae asientos de B")


@contextmanager
def _sin_topes_de_exportacion() -> Iterator[None]:
    """Varias descargas seguidas de la misma persona piden pausa o aprobación."""
    ajustes = get_settings()
    nombres = ("exportacion_pausa_segundos", "exportacion_umbral")
    previos = [getattr(ajustes, n) for n in nombres]
    ajustes.exportacion_pausa_segundos = 0
    ajustes.exportacion_umbral = 1_000_000
    try:
        yield
    finally:
        for nombre, valor in zip(nombres, previos, strict=True):
            setattr(ajustes, nombre, valor)


def _texto_pdf(contenido: bytes) -> str:
    """El texto de un PDF sin espacios: una celda angosta lo parte en renglones."""
    paginas = PdfReader(io.BytesIO(contenido)).pages
    return "".join("".join(p.extract_text().split()) for p in paginas)


def _columna_pdf(contenido: bytes, titulo: str, antes: str, despues: str) -> set[str]:
    """Celdas exactas de una columna de la tabla, ubicada por los títulos vecinos.

    Buscar un número corto dentro de todo el texto da falsos positivos. Los trozos
    seguidos de la columna son renglones de una misma celda.
    """
    celdas: set[str] = set()
    for pagina in PdfReader(io.BytesIO(contenido)).pages:
        trozos: list[tuple[float, str]] = []

        def anotar(texto: str, cm: Any, tm: Any, *_: Any) -> None:
            if texto.strip():
                trozos.append((round(tm[4], 1), texto.strip()))  # noqa: B023

        pagina.extract_text(visitor_text=anotar)
        izquierda = next((x for x, t in trozos if t == antes), None)
        derecha = next((x for x, t in trozos if t == despues), None)
        if izquierda is None or derecha is None:
            continue
        # solo bajo la cabecera: arriba, los filtros del reporte caen en ese ancho
        cabecera = next(
            (
                i
                for i, (x, t) in enumerate(trozos)
                if t == titulo and izquierda < x < derecha
            ),
            len(trozos),
        )
        # la tabla acaba en «Totales»: sus valores caen en el ancho de la columna
        fin = next(
            (i for i in range(cabecera, len(trozos)) if trozos[i][1] == "Totales"),
            len(trozos),
        )
        celda = ""
        for x, texto in [*trozos[cabecera + 1 : fin], (0.0, "")]:
            if izquierda < x < derecha:
                celda += texto
            elif celda:
                celdas.add(celda)
                celda = ""
    return celdas


def _pdf_trae_marca(texto: str) -> bool:
    return any("".join(m.decode().split()) in texto for m in MARCAS)


def libros_exportados(pedir: Pedir, informe: Informe) -> None:
    """#996: diario y mayor en CSV y PDF traen las líneas y sumas propias; la
    cartera de una cooperativa no se exporta desde la otra."""
    for de, otra in ((A, B), (B, A)):
        quien = "A" if de == A else "B"
        with _en(de), get_engine("cooperativa").connect() as conn:
            linea = conn.execute(_DEBITO_DE_CARTERA, {"e": de}).first()
            if linea is None:
                informe.fallo(996, f"{quien} no tiene desembolso que exportar")
                continue
            cuenta, asiento = linea
            fecha = conn.execute(
                select(_ASIENTO.c.FechaAsiento).where(
                    _ASIENTO.c.IdAsientoContable == asiento
                )
            ).scalar_one()
        rango = {"fechaDesde": str(fecha)[:10], "fechaHasta": str(fecha)[:10]}
        mayor_de = f"/contabilidad/cuentas-contables/{cuenta}/mayor/export"
        for nombre, camino, id_cuenta in (
            ("mayor", mayor_de, cuenta),
            ("diario", "/contabilidad/asientos/export", None),
        ):
            lineas, debitos, creditos = _movimientos(de, rango, id_cuenta)
            for formato in ("csv", "pdf"):
                que = f"{nombre} {formato} de {quien}"
                archivo = pedir(de, "GET", camino, params={**rango, "formato": formato})
                if archivo.status_code != 200:
                    informe.fallo(996, f"{que}: {_codigo(archivo)}")
                    continue
                if formato == "csv":
                    filas = list(
                        csv.DictReader(
                            io.StringIO(archivo.content.decode("utf-8-sig")),
                            delimiter=";",
                        )
                    )
                    cuadra = (
                        len(filas) == lineas
                        and sum(Decimal(f["Débito"] or 0) for f in filas) == debitos
                        and sum(Decimal(f["Crédito"] or 0) for f in filas) == creditos
                    )
                    ajeno = de == A and trae_marca(archivo.content)
                else:
                    texto = _texto_pdf(archivo.content)
                    cuadra = (
                        f"débitos{debitos:,.2f}" in texto
                        and f"créditos{creditos:,.2f}" in texto
                    )
                    ajeno = de == A and _pdf_trae_marca(texto)
                if ajeno:
                    informe.fallo(996, f"{que} trae datos de B")
                elif not lineas or not cuadra:
                    informe.fallo(996, f"{que} no trae exactamente sus movimientos")
                else:
                    informe.ok(996, f"{que}: solo sus movimientos")
        for formato in ("csv", "pdf"):
            cruzado = pedir(otra, "GET", mayor_de, params={**rango, "formato": formato})
            if cruzado.status_code != 404:
                informe.fallo(
                    996, f"mayor {formato} de {quien} desde la otra: {_codigo(cruzado)}"
                )


def comprobantes(pedir: Pedir, informe: Informe) -> None:
    """#996: el comprobante PDF de una transacción de B no se abre desde A."""
    _, transaccion = _una_cuenta(B)
    camino = f"/transacciones/{transaccion}/comprobante"
    suyo = pedir(B, "GET", camino)
    desde_a = pedir(A, "GET", camino)
    if desde_a.status_code == 200:
        informe.fallo(996, "A obtiene el comprobante PDF de B")
    elif suyo.status_code != 200:
        informe.aviso(996, f"B no imprime su comprobante: {_codigo(suyo)}")
    elif desde_a.status_code != 404:
        informe.fallo(996, f"comprobante de B desde A: {_codigo(desde_a)}")
    else:
        informe.ok(996, "el comprobante PDF de B responde 404 desde A")


# El mismo objetivo en las dos, con distinto resultado: distingue las filas del PDF
_MARCA_BITACORA = "ais-criterio-996"
_EN_BITACORA = {A: "Exitoso", B: "Fallido"}


def bitacora_exportada(pedir: Pedir, informe: Informe) -> None:
    """#996: la bitácora exportada en CSV y PDF solo trae eventos propios."""
    for de, resultado in _EN_BITACORA.items():
        with _en(de), get_engine("seguridad").begin() as conn:
            audit.registrar_en_transaccion(
                conn,
                audit.EventoAuditoria(
                    accion="CLI_EXPORTACION",
                    tabla="Clientes.Cliente",
                    id_registro=_MARCA_BITACORA,
                    resultado=resultado,  # pyright: ignore[reportArgumentType]
                    usuario=None,
                    ip="127.0.0.1",
                    descripcion="Evento sintetico del ensayo",
                ),
            )
    for de, otra in ((A, B), (B, A)):
        quien = "A" if de == A else "B"
        with _en(de), get_engine("seguridad").connect() as conn:
            propios = set(
                conn.execute(
                    text(
                        "SELECT AuditoriaID FROM Auditoria.Auditoria "
                        "WHERE IdEntidad = :e"
                    ),
                    {"e": de},
                ).scalars()
            )
        for formato in ("csv", "pdf"):
            que = f"bitácora {formato} de {quien}"
            archivo = pedir(
                de,
                "POST",
                "/auditoria/eventos/exportacion",
                json={
                    "desde": (hoy() - timedelta(days=1)).isoformat(),
                    "hasta": hoy().isoformat(),
                    "idObjetivo": _MARCA_BITACORA,
                    "formato": formato,
                },
            )
            if archivo.status_code != 200:
                informe.fallo(996, f"{que}: {_codigo(archivo)}")
                continue
            if formato == "csv":
                filas = csv.DictReader(io.StringIO(archivo.content.decode("utf-8-sig")))
                ids = {int(f["id"]) for f in filas if f["id"].isdigit()}
                trae_lo_suyo, ajeno = bool(ids), bool(ids - propios)
            else:
                texto = _texto_pdf(archivo.content)
                trae_lo_suyo = _EN_BITACORA[de] in texto
                ajeno = _EN_BITACORA[otra] in texto
            if ajeno:
                informe.fallo(996, f"{que} trae eventos de la otra")
            elif not trae_lo_suyo:
                informe.fallo(996, f"{que} no trae sus eventos")
            else:
                informe.ok(996, f"{que}: solo sus eventos")


def _ultima(de: int, codigo: str, desde: int = 0) -> Any:
    """(id, resultado) de la última ejecución propia posterior a `desde`."""
    with _en(de), get_engine("seguridad").connect() as conn:
        return conn.execute(
            text(
                "SELECT TOP 1 IdEjecucion, Resultado FROM Sistema.TareaEjecucion "
                "WHERE Codigo = :c AND IdEntidad = :e AND IdEjecucion > :d "
                "ORDER BY IdEjecucion DESC"
            ),
            {"c": codigo, "e": de, "d": desde},
        ).first()


def fallo_de_tarea(informe: Informe, corridas: list[str]) -> None:
    """#999: la tarea que falla en A queda fallida en A y corre bien en B."""
    if not corridas:
        informe.aviso(999, "ninguna tarea termina en el ensayo")
        return
    # Las de aprobaciones tienen su propio ejecutor: no se sustituyen en el registro
    codigo = next((c for c in corridas if c in registro.TAREAS), None)
    if codigo is None:
        informe.aviso(999, "ninguna tarea del registro termina en el ensayo")
        return

    def fallar_en_a() -> Conteo:
        if entidad.id_actual() == A:
            raise RuntimeError("fallo provocado")
        return Conteo()

    previas = {de: fila[0] if (fila := _ultima(de, codigo)) else 0 for de in (A, B)}
    original = registro.TAREAS[codigo]
    pendientes = planificador.pendientes
    registro.TAREAS[codigo] = Tarea(codigo, fallar_en_a)
    planificador.pendientes = lambda *_: [codigo]
    try:
        asyncio.run(planificador.ciclo_unico({}))
    finally:
        registro.TAREAS[codigo] = original
        planificador.pendientes = pendientes
    resultados = {
        de: fila[1] if (fila := _ultima(de, codigo, previas[de])) else None
        for de in (A, B)
    }
    if resultados == {A: "Fallido", B: "Exitoso"}:
        informe.ok(999, f"{codigo}: fallida en A y correcta en B")
    else:
        informe.fallo(999, f"resultados A={resultados[A]} B={resultados[B]}")


def _activar_devengo() -> None:
    """Sin fecha de activación CRE_DEVENGO se niega a correr. A la recibe desde el día
    siguiente a su último cierre: desde ahí no hay días cerrados que conciliar."""
    with _en(A), get_engine("cooperativa").connect() as conn:
        with conn.begin():
            cerrado = conn.execute(
                text(
                    "SELECT MAX(f.Fecha) FROM Contabilidad.CierreDiario c "
                    "JOIN Contabilidad.FechaContable f "
                    "ON f.IdFechaContable = c.IdFechaContable WHERE c.IdEntidad = :e"
                ),
                {"e": A},
            ).scalar()
            vigente = obtener_fecha_contable_actual(conn)["fecha"]
        inicio = vigente if cerrado is None else cerrado + timedelta(days=1)
        with conn.begin():
            general.programar(
                conn,
                "CRE_INICIO_DEVENGO",
                min(inicio, vigente, hoy()).isoformat(),
                hoy(),
                actor=datos_sinteticos.ACTOR_PARAMETRO,
            )


def _eventos_simulados(desde: datetime) -> list[dict[str, Any]]:
    """WorkOS sin red: un cambio de factor de alguien de A y otro de un desconocido."""
    with _en(A), get_engine("seguridad").connect() as conn:
        propio = conn.execute(
            text(
                "SELECT TOP 1 KeyUsuario FROM Organizacion.Usuarios "
                "WHERE IdEntidad = :e AND KeyUsuario LIKE 'user[_]%'"
            ),
            {"e": A},
        ).scalar()
    return [
        {
            "id": f"event_ensayo_{numero}",
            "event": "authentication_factor.verified",
            "created_at": datetime.now(UTC).isoformat(),
            "data": {"user_id": usuario},
        }
        for numero, usuario in enumerate((propio, "user_ensayo_ajeno"))
    ]


def _descuadres(de: int) -> set[tuple[int, Decimal]]:
    """(cuenta contable, saldo guardado menos sus líneas), con la regla de la tarea."""
    with _en(de), get_engine("cooperativa").connect() as conn, conn.begin():
        _, diferencias = verificacion_saldos.comparar(conn)
    return {(d.id_cuenta, d.diferencia) for d in diferencias}


def tareas_de_a(
    informe: Informe, corridas: list[str], heredados: set[tuple[int, Decimal]]
) -> None:
    """#1000: cada tarea corrida para A deja las filas de B como estaban."""
    registrada = next(e for e in entidad.registro() if e.id == A)
    _activar_devengo()
    leer = eventos_proveedor.leer
    eventos_proveedor.leer = _eventos_simulados
    _esperar_avisos(B)
    antes = huellas(B)
    sin_correr: list[str] = []
    cambian = directas = 0
    for codigo in sorted(set(registro.TAREAS) - set(GLOBALES)) + list(
        aprobaciones.CODIGOS
    ):
        try:
            previa = fila[0] if (fila := _ultima(A, codigo)) else 0
            try:
                planificador.ejecutar_codigo(codigo, registrada)
                # El ejecutor no lanza si quedaron errores: manda lo que registró
                nueva = _ultima(A, codigo, previa)
                if nueva is not None and nueva[1] == "Exitoso":
                    corridas.append(codigo)
                elif (
                    codigo == "CON_VERIFICAR_SALDOS"
                    and nueva is not None
                    and nueva[1] == "Parcial"
                    and heredados
                    and _descuadres(A) == heredados
                ):
                    # La tarea hace su trabajo: el descuadre es de los datos de la copia
                    corridas.append(codigo)
                    informe.aviso(
                        1000,
                        f"en la copia, {len(heredados)} cuentas contables de A ya "
                        "tenían saldo distinto de sus líneas antes de estos criterios; "
                        "la tarea las detecta y queda Parcial",
                    )
                else:
                    sin_correr.append(f"{codigo} ({nueva[1] if nueva else 'sin fila'})")
            except TareaRechazada:
                # Deshabilitada en la copia: se prueba su función, sin el ejecutor
                with entidad.en_entidad(registrada):
                    conteo = registro.TAREAS[codigo].funcion()
                if conteo.errores:
                    sin_correr.append(f"{codigo} ({conteo.errores} errores)")
                else:
                    directas += 1
        except Exception as exc:  # noqa: BLE001 - sin red varias no terminan
            # Solo el tipo y el código de negocio: nunca el mensaje
            detalle = getattr(exc, "detail", None)
            causa = detalle.get("code") if isinstance(detalle, dict) else None
            sin_correr.append(f"{codigo} ({causa or type(exc).__name__})")
        despues = huellas(B)
        if tablas := _cambiadas(antes, despues):
            cambian += 1
            informe.fallo(1000, f"{codigo} de A cambió {', '.join(tablas[:10])} de B")
        antes = despues
    eventos_proveedor.leer = leer
    # B es toda sintética: sus saldos salen solo de operaciones reales
    if de_b := _descuadres(B):
        informe.fallo(1000, f"{len(de_b)} cuentas contables de B no cuadran")
    if not cambian:
        informe.ok(
            1000,
            f"sin cambios en B con {len(corridas)} tareas de A por el ejecutor y "
            f"{directas} deshabilitadas en la copia por su función",
        )
    if sin_correr:
        informe.fallo(
            1000, f"no terminaron con éxito en el ensayo: {', '.join(sin_correr)}"
        )


def bitacora(informe: Informe) -> None:
    """#1008: la integridad se verifica por separado en cada una."""
    for de in (A, B):
        quien = "A" if de == A else "B"
        with _en(de):
            resultado = integridad.verificar(hoy() - timedelta(days=1), hoy(), None)
        if resultado is None:
            informe.aviso(1008, f"{quien} no tiene eventos encadenados en el rango")
        elif resultado.resultado == "Integra":
            informe.ok(1008, f"la cadena de {quien} está íntegra")
        elif de == B:
            informe.fallo(1008, "la cadena de B sale rota")
        else:
            informe.aviso(1008, "la cadena de A sale rota en la copia")


def cierre(pedir: Pedir, informe: Informe) -> None:
    """#1001: cerrar el día de B no cambia la fecha ni bloquea a A."""
    camino = "/contabilidad/cierres-diarios"
    antes_a = pedir(A, "GET", f"{camino}/pendiente")
    toca = pedir(B, "GET", f"{camino}/pendiente")
    if toca.status_code != 200 or not toca.json().get("fecha"):
        informe.aviso(1001, f"B no tiene día por cerrar: {_codigo(toca)}")
        return
    negocio = _negocio(A)
    hecho = pedir(B, "POST", camino, json={"fecha": toca.json()["fecha"]})
    if hecho.status_code != 201:
        pasos = [
            str(p["codigo"])
            for p in toca.json().get("pasos", [])
            if p.get("estado") == "FALLIDO"
        ]
        informe.aviso(1001, f"B no cerró: {_codigo(hecho)} {', '.join(pasos)}")
        return
    if tablas := _cambiadas(negocio, _negocio(A)):
        informe.fallo(1001, f"cerrar B cambió {', '.join(tablas[:10])} de A")
    despues_a = pedir(A, "GET", f"{camino}/pendiente")
    campos = ("fecha", "ultimoCerrado")
    if antes_a.status_code == despues_a.status_code == 200:
        if any(antes_a.json().get(c) != despues_a.json().get(c) for c in campos):
            informe.fallo(1001, "cerrar B cambió el día pendiente de A")
    else:
        informe.aviso(1001, f"pendiente de A: {_codigo(despues_a)}")
    propia, _ = _una_cuenta(A)
    _depositar(A, propia, f"sint:e{A}:criterio:2")
    informe.ok(1001, "B cerró su día y A siguió con su fecha y operando")


def _siguiente_asiento(de: int, fecha: date) -> str:
    """El número que recibiría el próximo asiento de la matriz; no escribe nada."""
    with _en(de), get_engine("cooperativa").connect() as conn:
        agencia = datos_sinteticos._agencia(conn, de)[0]
        conn.commit()
        with conn.begin():
            return contabilidad.generar_numero_asiento(conn, fecha, agencia)


def _ultimo_asiento(de: int) -> tuple[date, str]:
    with _en(de), get_engine("cooperativa").connect() as conn:
        fecha, numero = conn.execute(
            text(
                "SELECT TOP 1 FechaAsiento, NumeroAsiento "
                "FROM Contabilidad.AsientoContable WHERE IdEntidad = :e "
                "ORDER BY IdAsientoContable DESC"
            ),
            {"e": de},
        ).one()
    return fecha, str(numero).strip()


def numeracion_de_asientos(informe: Informe) -> None:
    """#984: cada cooperativa numera sus asientos sin contar los de la otra."""
    propia, _ = _una_cuenta(A)
    ajena, _ = _una_cuenta(B)
    _depositar(A, propia, "sint:criterio:numero:1")
    fecha, primero = _ultimo_asiento(A)
    de_b = _siguiente_asiento(B, fecha)
    _depositar(A, propia, "sint:criterio:numero:2")
    _, segundo = _ultimo_asiento(A)
    if int(segundo[-6:]) <= int(primero[-6:]):
        informe.fallo(984, "la numeración de asientos de A no avanzó")
    elif _siguiente_asiento(B, fecha) != de_b:
        informe.fallo(984, "un asiento de A movió la numeración de B")
    else:
        _depositar(B, ajena, "sint:criterio:numero:3")
        if _ultimo_asiento(B)[1] != de_b:
            informe.fallo(984, "el asiento de B no tomó su propio número siguiente")
        else:
            informe.ok(984, "la numeración de asientos de cada una es independiente")


_MESES_ABIERTOS = text(
    "SELECT p.Anio, p.Mes FROM Contabilidad.PeriodoContable AS p "
    "WHERE p.IdEntidad = :e AND p.Estado = 'ABIERTO' AND EXISTS ("
    "SELECT 1 FROM Contabilidad.FechaContable AS f WHERE f.IdEntidad = :e "
    "AND f.EsDiaContable = 1 AND YEAR(f.Fecha) = p.Anio AND MONTH(f.Fecha) = p.Mes) "
    "ORDER BY p.Anio, p.Mes"
)
_DIAS_SIN_CIERRE = text(
    "SELECT f.IdFechaContable FROM Contabilidad.FechaContable AS f "
    "WHERE f.IdEntidad = :e AND f.EsDiaContable = 1 "
    "AND f.Fecha BETWEEN :desde AND :hasta AND NOT EXISTS ("
    "SELECT 1 FROM Contabilidad.CierreDiario AS c WHERE c.IdEntidad = :e "
    "AND c.IdFechaContable = f.IdFechaContable)"
)


def _estado_del_mes(de: int, mes: cierre_mensual.Mes) -> str | None:
    with _en(de), get_engine("cooperativa").connect() as conn:
        fila = mensual.periodo(conn, mes.anio, mes.mes)
    return None if fila is None else str(fila["estado"]).strip()


def cierre_del_mes(informe: Informe) -> None:
    """#984: B cierra un mes y el mismo mes de A sigue abierto y sin cambios."""
    actor = datos_sinteticos.actor_sistema()
    with _en(B), get_engine("cooperativa").connect() as conn:
        abiertos = conn.execute(_MESES_ABIERTOS, {"e": B}).all()
    mes = next(
        (
            m
            for anio, numero in abiertos
            if _estado_del_mes(A, m := cierre_mensual.Mes(anio, numero)) == "ABIERTO"
        ),
        None,
    )
    if mes is None:
        informe.fallo(984, "no hay un mes abierto en las dos cooperativas")
        return
    antes = _negocio(A)
    fallos = informe.fallos
    with _en(B), get_engine("cooperativa").connect() as conn:
        # Los días se dan por cerrados: el cierre diario ya se prueba en #1001
        with conn.begin():
            dias = conn.execute(
                _DIAS_SIN_CIERRE, {"e": B, "desde": mes.desde, "hasta": mes.hasta}
            ).scalars()
            for dia in dias.all():
                diario.insertar_cierre(
                    conn,
                    {
                        "id": dia,
                        "actor": actor,
                        "numero_asientos": 0,
                        "total_debitos": 0,
                        "total_creditos": 0,
                    },
                )
        try:
            with conn.begin():
                cierre_mensual.cerrar(conn, cierre_mensual.objetivo_periodo(mes), actor)
        except HTTPException as exc:
            detalle: Any = exc.detail
            bloqueos = [b.split(":")[0] for b in detalle.get("bloqueos", [])]
            informe.fallo(
                984,
                f"B no cerró el mes: {detalle.get('code')} {', '.join(bloqueos)}",
            )
            return
    if tablas := _cambiadas(antes, _negocio(A)):
        informe.fallo(984, f"cerrar el mes de B cambió {', '.join(tablas[:10])} de A")
    if _estado_del_mes(B, mes) != "CERRADO":
        informe.fallo(984, "el mes de B no quedó cerrado")
    elif _estado_del_mes(A, mes) != "ABIERTO":
        informe.fallo(984, "cerrar el mes de B cerró el de A")
    elif informe.fallos == fallos:
        informe.ok(984, f"B cerró {mes.id} y ese mes de A sigue abierto")


# El mismo código en las dos: cada cooperativa tiene sus terminales
_CODIGO_ATM = "AISPRUEB"
_FUNCIONES_ATM = (
    "FUNCION_ATM_RETIRO",
    "FUNCION_ATM_TRANSFERENCIA",
    "FUNCION_ATM_REVERSO",
)
_SIN_RECURSO = (
    "CUENTA_NO_ENCONTRADA",
    "CUENTA_DESTINO_NO_ENCONTRADA",
    "TRANSACCION_NO_ENCONTRADA",
)


def _terminal(de: int) -> int:
    """El terminal de prueba de una cooperativa; lo crea si falta."""
    with _en(de), get_engine("cooperativa").connect() as conn, conn.begin():
        existente = conn.execute(
            text("SELECT IdATM FROM ATM.ATM WHERE IdEntidad = :e AND CodigoATM = :c"),
            {"e": de, "c": _CODIGO_ATM},
        ).scalar()
        if existente is not None:
            return int(existente)
        canal = conn.execute(
            text(
                "SELECT TOP 1 IdCanal FROM Canal.Canal "
                "WHERE Estado = 'A' AND RequiereTarjeta = 1 AND RequierePin = 1 "
                "AND RequiereTerminal = 1 "
                "ORDER BY CASE WHEN CodigoCanal = 'ATM' THEN 0 ELSE 1 END"
            )
        ).scalar_one()
        return terminales_repository.insertar(
            conn,
            {
                "codigo_atm": _CODIGO_ATM,
                "codigo_adquirente": "AIS01",
                "tipo_terminal": "ATM",
                "id_canal": canal,
                "id_agencia": datos_sinteticos._agencia(conn, de)[0],
                "ubicacion": None,
                "numero_serie_atm": None,
                "fecha_instalacion": hoy(),
            },
        )


def _habilitar_operaciones_atm() -> None:
    """Deshabilitadas, el rechazo no probaría nada sobre la cuenta ajena."""
    for clave in _FUNCIONES_ATM:
        with _en(A), get_engine("cooperativa").connect() as conn:
            try:
                with conn.begin():
                    general.programar(
                        conn,
                        clave,
                        "true",
                        hoy(),
                        actor=datos_sinteticos.ACTOR_PARAMETRO,
                    )
            except (HTTPException, SQLAlchemyError):
                pass  # ya habilitada o no programable: lo dirá el código de la respuesta


def _credenciales(carpeta: Path) -> dict[int, str]:
    """Credencial de terminal de cada cooperativa y clave de firma, solo para esta
    corrida."""
    ahora = datetime.now(UTC)
    registro, cabeceras = {}, {}
    for de in (A, B):
        secreto = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=")
        identificador = f"ais-criterio-989-{de:05d}"
        registro[identificador] = {
            "codigoATM": _CODIGO_ATM,
            "sha256": hashlib.sha256(secreto).hexdigest(),
            "enabled": True,
            "notBefore": (ahora - timedelta(minutes=1)).isoformat(),
            "expiresAt": (ahora + timedelta(hours=1)).isoformat(),
            "auditUserId": datos_sinteticos.actor_sistema(),
            "entidad": de,
        }
        cabeceras[de] = f"{identificador}.{secreto.decode()}"
    archivo = carpeta / "terminales.json"
    archivo.write_text(json.dumps(registro), encoding="utf-8")
    ajustes = get_settings()
    ajustes.atm_terminal_credentials_file = str(archivo)
    ajustes.atm_jwt_private_key_pem = SecretStr(
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )
    ajustes.atm_jwt_issuer = "ensayo"
    ajustes.atm_jwt_audience = "ensayo"
    return cabeceras


def _sesion(de: int, id_atm: int, cuenta: int) -> str:
    """Sesión firmada por la aplicación, con una cuenta que el ingreso real no daría."""
    with _en(de):
        return sesion_atm.emitir_sesion_atm(
            AccesoATMValidado(
                id_atm,
                2_000_000_000,
                "Prueba",
                [
                    CuentaATM(
                        id_cuenta=cuenta,
                        numero_cuenta_enmascarado="****",
                        tipo_cuenta="Ahorro",
                    )
                ],
                pin_version=version_desde_fecha(datetime(2027, 1, 1)),
            )
        ).session_token


def _sin_verificar_pin(
    sesion: Annotated[sesion_atm.SesionATM, Depends(sesion_atm.require_sesion_atm)],
) -> sesion_atm.SesionATM:
    """Sin HSM ni tarjeta en el ensayo; la firma y la entidad sí se comprueban."""
    return sesion


def _denegados_atm(de: int) -> int:
    """Rechazos de movimientos ATM en la bitácora de una cooperativa."""
    with _en(de), get_engine("seguridad").connect() as conn:
        return conn.execute(
            text(
                "SELECT COUNT(*) FROM Auditoria.Auditoria WHERE IdEntidad = :e "
                "AND NombreAccion = 'ACCESO_DENEGADO' "
                "AND Descripcion LIKE '401 GET %/atm/movimientos %'"
            ),
            {"e": de},
        ).scalar_one()


def cajero(pedir: Pedir, informe: Informe) -> None:
    """#989: un terminal de A no lee ni mueve la cuenta de B."""
    propia, _ = _una_cuenta(A)
    ajena, transaccion = _una_cuenta(B)
    terminales = {de: _terminal(de) for de in (A, B)}
    _habilitar_operaciones_atm()
    with _en(A), get_engine("cooperativa").connect() as conn:
        numero = conn.execute(
            select(_CUENTA.c.NumeroCuenta).where(_CUENTA.c.IdCuenta == propia)
        ).scalar_one()
    ajustes = get_settings()
    nombres = (
        "atm_terminal_credentials_file",
        "atm_jwt_private_key_pem",
        "atm_jwt_issuer",
        "atm_jwt_audience",
    )
    previos = {n: getattr(ajustes, n) for n in nombres}
    app.dependency_overrides[sesion_atm.require_sesion_pin_actual] = _sin_verificar_pin
    try:
        with tempfile.TemporaryDirectory() as carpeta:
            cabeceras = _credenciales(Path(carpeta))

            def desde(terminal: int, de: int, metodo: str, ruta: str, **datos: Any):
                return pedir(
                    terminal,
                    metodo,
                    f"/atm/{ruta}",
                    headers={
                        "X-ATM-Credential": cabeceras[terminal],
                        "Authorization": "Bearer " + _sesion(de, terminales[de], ajena),
                    },
                    **datos,
                )

            movimientos = {"params": {"idCuenta": ajena}}
            control = desde(B, B, "GET", "movimientos", **movimientos)
            if control.status_code != 200 or not control.json():
                informe.fallo(989, f"control: B no ve los suyos: {_codigo(control)}")
                return
            fallos = informe.fallos
            # Antes de la foto de B: la sesión es suya y el rechazo va a su bitácora
            denegados = _denegados_atm(B)
            cruzada = desde(A, B, "GET", "movimientos", **movimientos)
            if cruzada.status_code != 401:
                informe.fallo(989, f"terminal de A con sesión de B: {_codigo(cruzada)}")
            elif _denegados_atm(B) != denegados + 1:
                informe.fallo(989, "el rechazo no quedó en la bitácora de B")
            _esperar_avisos(B)
            antes = huellas(B)
            vista = desde(A, A, "GET", "movimientos", **movimientos)
            if vista.status_code != 200:
                informe.fallo(989, f"movimientos de A sobre B: {_codigo(vista)}")
            elif vista.json():
                informe.fallo(989, "el terminal de A lee movimientos de B")
            operaciones = (
                (
                    "consulta-saldo",
                    {"idCuenta": ajena, "registroUnico": "AIS989000001"},
                ),
                (
                    "retiros",
                    {"idCuenta": ajena, "monto": 20, "registroUnico": "AIS989000002"},
                ),
                (
                    "transferencias",
                    {
                        "idCuentaOrigen": ajena,
                        "numeroCuentaDestino": str(numero).strip(),
                        "monto": 5,
                        "registroUnico": "AIS989000003",
                    },
                ),
                (
                    "reversos",
                    {"idTransaccion": transaccion, "motivo": "OTRO"},
                ),
            )
            for ruta, cuerpo in operaciones:
                respuesta = desde(A, A, "POST", ruta, json=cuerpo)
                if respuesta.status_code < 400:
                    informe.fallo(989, f"{ruta} de A sobre B: {_codigo(respuesta)}")
                elif _codigo(respuesta).split()[-1] not in _SIN_RECURSO:
                    informe.fallo(
                        989, f"{ruta} rechazada por otra causa: {_codigo(respuesta)}"
                    )
                else:
                    informe.ok(989, f"{ruta} de A sobre B: {_codigo(respuesta)}")
            if tablas := _cambiadas(antes, huellas(B)):
                informe.fallo(
                    989, f"el cajero de A cambió {', '.join(tablas[:10])} de B"
                )
            if informe.fallos == fallos:
                informe.ok(989, "el terminal de A no leyó ni cambió la cuenta de B")
    finally:
        app.dependency_overrides.pop(sesion_atm.require_sesion_pin_actual, None)
        for nombre, valor in previos.items():
            setattr(ajustes, nombre, valor)


def conciliacion(informe: Informe) -> None:
    """#985: ninguna fila sin cooperativa; los saldos de B son los de sus movimientos."""
    if nulas := conciliar_entidades.sin_entidad():
        informe.fallo(985, f"{nulas} columnas propias admiten filas sin cooperativa")
    for registrada in entidad.registro():
        if registrada.id not in (A, B):
            continue
        quien = "A" if registrada.id == A else "B"
        r = conciliar_entidades.conciliar(registrada)
        texto = (
            f"{quien}: {r.cuentas} cuentas, {r.saldos_distintos} con saldo distinto, "
            f"{r.asientos_descuadrados} asientos descuadrados"
        )
        if r.saldos_distintos or r.asientos_descuadrados:
            if registrada.id == B:
                informe.fallo(985, texto)
            else:
                informe.aviso(985, f"en la copia, {texto}")
        else:
            informe.ok(985, texto)


_OBJETOS = text(
    "SELECT s.name + '.' + o.name, o.type_desc, "
    "CASE WHEN m.execute_as_principal_id IS NULL THEN 0 ELSE 1 END "
    "FROM sys.sql_modules AS m JOIN sys.objects AS o ON o.object_id = m.object_id "
    "JOIN sys.schemas AS s ON s.schema_id = o.schema_id ORDER BY 1"
)


def _fuentes() -> str:
    """El SQL versionado, para saber qué objetos existen solo en la base."""
    raiz = Path(__file__).resolve().parents[1]
    return "\n".join(
        archivo.read_text(encoding="utf-8-sig", errors="replace")
        for carpeta in ("migrations", "scripts", "sql")
        for archivo in sorted((raiz / carpeta).rglob("*.sql"))
    ).lower()


def objetos_sql(informe: Informe) -> None:
    """#993: inventario de objetos; las vistas, leídas por A, no traen filas de B."""
    fuentes = _fuentes()
    for base in ("cooperativa", "seguridad"):
        with _en(A), get_engine(base).connect() as conn:  # pyright: ignore[reportArgumentType]
            objetos = conn.execute(_OBJETOS).all()
            vistas_con_entidad = set(
                conn.execute(
                    text(
                        "SELECT s.name + '.' + v.name FROM sys.views AS v "
                        "JOIN sys.schemas AS s ON s.schema_id = v.schema_id "
                        "JOIN sys.columns AS c ON c.object_id = v.object_id "
                        "WHERE c.name = N'IdEntidad'"
                    )
                ).scalars()
            )
            for nombre, tipo, como_otro in objetos:
                marcas = []
                if nombre.split(".", 1)[1].lower() not in fuentes:
                    marcas.append("solo en la base")
                if como_otro:
                    marcas.append("EXECUTE AS")
                if nombre in vistas_con_entidad:
                    esquema, vista = nombre.split(".", 1)
                    filas = table(vista, column("IdEntidad"), schema=esquema)
                    ajenas = conn.execute(
                        select(func.count())
                        .select_from(filas)
                        .where(filas.c.IdEntidad == B)
                    ).scalar_one()
                    if ajenas:
                        informe.fallo(993, f"{nombre} muestra a A filas de B")
                    marcas.append("sin filas de B para A")
                sufijo = f" [{', '.join(marcas)}]" if marcas else ""
                informe.ok(993, f"{base} {tipo} {nombre}{sufijo}")


def _invocar_objetos(informe: Informe) -> None:
    # Un aviso pendiente cambiaría filas mientras se comparan las fotos
    _esperar_avisos(A)
    _esperar_avisos(B)
    cuenta, transaccion = _una_cuenta(B)
    probar_objetos_sql.invocar(informe, cuenta, transaccion)


def _correr() -> int:
    pedir = preparar()
    asegurar_operador_de_b()
    informe = Informe()
    corridas: list[str] = []
    # Antes de que estos criterios escriban nada
    heredados = _descuadres(A)
    partes: tuple[tuple[int, Callable[[], Any]], ...] = (
        (985, lambda: conciliacion(informe)),
        (993, lambda: objetos_sql(informe)),
        (995, lambda: depositos(pedir, informe)),
        (996, lambda: creditos(informe)),
        (996, lambda: reportes(pedir, informe)),
        (996, lambda: mayor(pedir, informe)),
        (996, lambda: libros_exportados(pedir, informe)),
        (996, lambda: comprobantes(pedir, informe)),
        (996, lambda: bitacora_exportada(pedir, informe)),
        # Con el crédito de B ya creado; todo lo que invoca se deshace
        (993, lambda: _invocar_objetos(informe)),
        (997, lambda: paralelo(informe)),
        (984, lambda: numeracion_de_asientos(informe)),
        (1000, lambda: tareas_de_a(informe, corridas, heredados)),
        (999, lambda: fallo_de_tarea(informe, corridas)),
        (1008, lambda: bitacora(informe)),
        # Deja un día de B cerrado, que la cartera necesita como corte
        (1001, lambda: cierre(pedir, informe)),
        (996, lambda: cartera(pedir, informe)),
        # Después del cierre: sus terminales no deben contar en el día de B
        (989, lambda: cajero(pedir, informe)),
        # El último: deja un mes de B cerrado
        (984, lambda: cierre_del_mes(informe)),
    )
    for issue, parte in partes:
        try:
            with _sin_topes_de_exportacion():
                parte()
        except Exception as exc:  # noqa: BLE001 - el log es público: ni texto ni valores
            lugar = traceback.extract_tb(exc.__traceback__)[-1]
            informe.fallo(
                issue,
                f"interrumpido, {type(exc).__name__} en "
                f"{Path(lugar.filename).name}:{lugar.lineno}",
            )
    return 1 if informe.fallos else 0


def main() -> int:
    try:
        return _correr()
    except Exception as exc:  # noqa: BLE001 - el log es público: ni texto ni valores
        print(f"fallo: interrumpido, {type(exc).__name__}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
