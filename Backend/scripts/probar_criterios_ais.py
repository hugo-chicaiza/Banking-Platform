"""Criterios de AIS que piden dos cooperativas con datos, sobre SQL Server real.

La aplicación, sus consultas y las políticas de fila son las reales; solo se simula
WorkOS y no hay red. SOLO contra bases `*_desechable` locales, después de
`scripts.datos_sinteticos`. No imprime datos.

    python -m scripts.probar_criterios_ais

Falla si una cooperativa lee o cambia algo de la otra. Lo que la copia no deja
comprobar sale como aviso. La copia trae datos de A; la B es toda sintética: por eso
un descuadre propio de A se avisa y uno de B es un fallo.
"""

import asyncio
import sys
import time
import traceback
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy import column, func, insert, select, table, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import entidad
from app.core.database.db import get_engine
from app.core.tareas import planificador, registro
from app.core.tareas.catalogo import GLOBALES
from app.core.tareas.ejecutor import Conteo, Tarea, TareaRechazada
from app.modules.auditoria import integridad
from app.modules.parametros.service import hoy
from app.modules.transacciones.numeracion import bloquear_numeracion
from scripts import conciliar_entidades, datos_sinteticos
from scripts.datos_entidad import ErrorDatos, describir
from scripts.probar_fuga_api import A, B, _en, huellas, preparar, trae_marca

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
            informe.aviso(996, f"{quien} sin crédito sintético: {exc}")
        except HTTPException as exc:
            codigo = exc.detail["code"]  # pyright: ignore[reportArgumentType]
            informe.aviso(996, f"{quien} sin crédito sintético: {codigo}")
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
            informe.aviso(996, f"{quien} no tiene desembolso que ver en el mayor")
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
            informe.aviso(996, f"mayor de {quien}: {_codigo(suyo)}")
            continue
        vistos = {m["idAsientoContable"] for m in suyo.json()["movimientos"]}
        if asiento not in vistos:
            informe.fallo(996, f"el mayor de {quien} no trae su desembolso")
        elif ajeno.status_code == 200 and asiento in {
            m["idAsientoContable"] for m in ajeno.json()["movimientos"]
        }:
            informe.fallo(996, f"el mayor de {quien} se ve desde la otra")
        elif ajeno.status_code not in (200, 404):
            informe.aviso(996, f"mayor de {quien} desde la otra: {_codigo(ajeno)}")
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
            informe.aviso(996, f"cartera de {quien}: no tiene un día cerrado")
            continue
        vista = pedir(
            de,
            "POST",
            "/reportes/CRE-01/vista",
            json={"filtros": {"corte": corte}, "pageSize": 100},
        )
        if vista.status_code != 200:
            informe.aviso(996, f"cartera de {quien}: {_codigo(vista)}")
            continue
        listados = {f["credito"] for f in vista.json()["items"] if f.get("credito")}
        if listados & creditos_de[otra]:
            informe.fallo(996, f"la cartera de {quien} trae créditos de la otra")
        elif not listados & creditos_de[de]:
            informe.aviso(996, f"la cartera de {quien} al corte no lista créditos")
        else:
            informe.ok(996, f"la cartera de {quien} lista solo créditos propios")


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
                informe.aviso(996, f"{nombre} de {quien}: {_codigo(respuesta)}")
            elif de == A and trae_marca(respuesta.content):
                informe.fallo(996, f"{nombre} de A trae datos de B")
        if balance.status_code == 200:
            totales = balance.json()["totales"]
            cuadra = totales["cuadra"] and totales["debitos"] == totales["creditos"]
            if cuadra and Decimal(str(totales["debitos"])) > 0:
                informe.ok(996, f"el balance de {quien} cuadra")
            elif de == B:
                informe.fallo(996, "el balance de B no cuadra o está vacío")
            else:
                informe.aviso(996, "el balance de A no cuadra en la copia")
        if lista.status_code == 200 and de == A:
            vistos = {a.get("idAsiento") for a in lista.json()["items"]}
            if vistos & de_b:
                informe.fallo(996, "la lista de asientos de A trae asientos de B")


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
    codigo = corridas[0]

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


def tareas_de_a(informe: Informe, corridas: list[str]) -> None:
    """#1000: cada tarea corrida para A deja las filas de B como estaban."""
    registrada = next(e for e in entidad.registro() if e.id == A)
    _esperar_avisos(B)
    antes = huellas(B)
    sin_correr: list[str] = []
    cambian = directas = 0
    for codigo in sorted(set(registro.TAREAS) - set(GLOBALES)):
        try:
            try:
                planificador.ejecutar_codigo(codigo, registrada)
                corridas.append(codigo)
            except TareaRechazada:
                # Deshabilitada en la copia: se prueba su función, sin el ejecutor
                with entidad.en_entidad(registrada):
                    registro.TAREAS[codigo].funcion()
                directas += 1
        except Exception as exc:  # noqa: BLE001 - sin red varias no terminan
            # Solo el tipo: deja ver la causa sin publicar el mensaje
            sin_correr.append(f"{codigo} ({type(exc).__name__})")
        despues = huellas(B)
        if tablas := _cambiadas(antes, despues):
            cambian += 1
            informe.fallo(1000, f"{codigo} de A cambió {', '.join(tablas[:10])} de B")
        antes = despues
    if not cambian:
        informe.ok(
            1000,
            f"sin cambios en B con {len(corridas)} tareas de A por el ejecutor y "
            f"{directas} deshabilitadas en la copia por su función",
        )
    if sin_correr:
        informe.aviso(1000, f"no terminaron en el ensayo: {', '.join(sin_correr)}")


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


def _correr() -> int:
    pedir = preparar()
    asegurar_operador_de_b()
    informe = Informe()
    corridas: list[str] = []
    partes: tuple[tuple[int, Callable[[], Any]], ...] = (
        (985, lambda: conciliacion(informe)),
        (993, lambda: objetos_sql(informe)),
        (995, lambda: depositos(pedir, informe)),
        (996, lambda: creditos(informe)),
        (996, lambda: reportes(pedir, informe)),
        (996, lambda: mayor(pedir, informe)),
        (997, lambda: paralelo(informe)),
        (1000, lambda: tareas_de_a(informe, corridas)),
        (999, lambda: fallo_de_tarea(informe, corridas)),
        (1008, lambda: bitacora(informe)),
        # Deja un día de B cerrado, que la cartera necesita como corte
        (1001, lambda: cierre(pedir, informe)),
        (996, lambda: cartera(pedir, informe)),
    )
    for issue, parte in partes:
        try:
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
