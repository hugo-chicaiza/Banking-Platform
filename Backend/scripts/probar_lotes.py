"""PAR-I08.2 (#890) sobre SQL Server real: cargar, rechazar, corregir y no repetir.

Como `scripts.probar_criterios_ais`: aplicación y políticas reales, WorkOS simulado, solo
contra bases `*_desechable` y con los datos sintéticos de la cooperativa B. No imprime datos.

    python -m scripts.probar_lotes
"""

import json
import sys
import traceback
from typing import Any

from sqlalchemy import Connection, column, func, select, table

from app.core.database.db import get_engine
from app.modules.clientes.habilitacion import cliente_habilitado
from app.modules.cuentas.service import rol_para_apertura
from app.modules.organizacion import socios
from app.modules.parametros.service import hoy
from app.modules.productos import service as productos
from app.modules.sistema.lotes import exportacion
from scripts.probar_fuga_api import A, B, _en, preparar

_NADIE = 2_000_000_000
_ENVIO = table("Envio", column("IdEntidad"), column("Evento"), schema="Notificaciones")
_CLIENTE = table("Cliente", column("IdEntidad"), column("IdCliente"), schema="Clientes")
_SUBPRODUCTO = table(
    "SubProducto",
    column("IdEntidad"),
    column("IdSubProducto"),
    schema="ProductosFinancieros",
)


def _abre(conn: Connection, cliente: int, sub: int) -> bool:
    fecha = hoy()
    try:
        if (
            productos.condiciones_vigentes(conn, sub, fecha, "FICHA") is None
            or not cliente_habilitado(conn, cliente, fecha).habilitado
            or not productos.cliente_elegible(conn, cliente, sub, fecha)[0]
            or rol_para_apertura(conn, "Natural", None, fecha) is not None
        ):
            return False
        socios.exigir(conn, cliente)
    except Exception:  # noqa: BLE001 - ese par no sirve
        return False
    return True


def pares_que_abren(cuantos: int) -> list[dict[str, int]]:
    """(socio, subproducto) de B con los que la apertura no tiene impedimento. Solo lee."""
    pares: list[dict[str, int]] = []
    with _en(B), get_engine("cooperativa").connect() as conn:
        clientes = (
            conn.execute(
                select(_CLIENTE.c.IdCliente).where(_CLIENTE.c.IdEntidad == B).limit(60)
            )
            .scalars()
            .all()
        )
        subproductos = (
            conn.execute(
                select(_SUBPRODUCTO.c.IdSubProducto).where(
                    _SUBPRODUCTO.c.IdEntidad == B
                )
            )
            .scalars()
            .all()
        )
        for cliente in clientes:
            sub = next((s for s in subproductos if _abre(conn, cliente, s)), None)
            if sub is not None:
                pares.append({"idCliente": cliente, "idSubProducto": sub})
            if len(pares) == cuantos:
                break
        conn.rollback()
    return pares


def _programado(pedir: Any, exigir: Any, fallos: list[str]) -> None:
    """#891: falla el destino, avisa una vez y al reintentar envía una sola vez."""
    definicion = pedir(
        B,
        "POST",
        "/sistema/lotes/definiciones",
        json={
            "codigo": "ENSAYO_EXPORTA",
            "nombre": "Ensayo de exportación",
            "proceso": "CUENTAS",
            "sentido": "EXPORTAR",
            "formato": "EXCEL",
            "columnas": [
                {"nombre": "numeroCuenta"},
                {"nombre": "saldo", "tipo": "DECIMAL"},
            ],
            "totalesControl": ["saldo"],
        },
    ).json()
    programada = pedir(
        B,
        "POST",
        "/sistema/lotes/programaciones",
        json={"idDefinicion": definicion.get("idDefinicion"), "cadaMinutos": 60},
    )
    if programada.status_code != 201:
        fallos.append(f"no se pudo programar: {programada.json().get('code')}")
        return
    enviados: list[str] = []

    def destino_caido(nombre: str, contenido: bytes) -> None:
        raise ConnectionError

    real = exportacion.enviar
    try:
        with _en(B):
            exportacion.enviar = destino_caido
            primera, segunda = exportacion.ejecutar(), exportacion.ejecutar()
            exportacion.enviar = lambda nombre, contenido: enviados.append(nombre)
            tercera, cuarta = exportacion.ejecutar(), exportacion.ejecutar()
    finally:
        exportacion.enviar = real
    exigir(primera.errores == 1 and segunda.errores == 1, "el fallo no quedó contado")
    exigir(len(enviados) == 1 and tercera.modificados == 1, f"envíos: {len(enviados)}")
    exigir(cuarta.procesados == 0, "se volvió a generar antes de tiempo")
    with _en(B), get_engine("cooperativa").connect() as conn:
        avisos = conn.execute(
            select(func.count())
            .select_from(_ENVIO)
            .where(
                _ENVIO.c.Evento == "ARCHIVO_PROGRAMADO_FALLIDO", _ENVIO.c.IdEntidad == B
            )
        ).scalar_one()
    exigir(avisos == 1, f"avisos al responsable: {avisos}")
    if not fallos:
        print(
            "criterio #891: fallo registrado y avisado una vez; al reintentar, un envío"
        )


def _correr() -> int:
    pedir = preparar()
    fallos: list[str] = []

    def exigir(condicion: bool, que: str) -> None:
        if not condicion:
            fallos.append(que)

    definicion = pedir(
        B,
        "POST",
        "/sistema/lotes/definiciones",
        json={
            "codigo": "ENSAYO_CUENTAS",
            "nombre": "Ensayo de cuentas",
            "proceso": "CUENTAS",
            "formato": "JSON",
            "columnas": [
                {"nombre": "idCliente", "tipo": "ENTERO"},
                {"nombre": "idSubProducto", "tipo": "ENTERO"},
            ],
        },
    )
    if definicion.status_code != 201:
        print(f"fallo: no se creó la definición ({definicion.json().get('code')})")
        return 1
    numero = definicion.json()["idDefinicion"]

    def cargar(e: int, filas: list[dict[str, int]]) -> Any:
        return pedir(
            e,
            "POST",
            "/sistema/lotes",
            params={
                "definicion": numero,
                "archivo": "e.json",
                "totalFilas": len(filas),
            },
            content=json.dumps(filas).encode(),
        )

    pares = pares_que_abren(10)
    malas = [{"idCliente": _NADIE, "idSubProducto": _NADIE - n} for n in (1, 2)]
    buenas = pares[:-2] if len(pares) > 2 else []
    respuesta = cargar(B, buenas + malas)
    if respuesta.status_code != 201:
        print(
            f"fallo: la carga respondió {respuesta.status_code} "
            f"({respuesta.json().get('code')})"
        )
        return 1
    lote = respuesta.json()
    exigir(
        (lote["aplicadas"], lote["rechazadas"]) == (len(buenas), 2),
        f"primera carga: {lote['aplicadas']} aplicadas y {lote['rechazadas']} "
        f"rechazadas de {len(buenas)} buenas y 2 malas; motivos "
        f"{sorted({str(f['motivo']).split(':')[0] for f in lote['filas'] if f['motivo']})}",
    )
    exigir(
        all(f["motivo"] for f in lote["filas"] if f["estado"] == "RECHAZADA"),
        "hay filas rechazadas sin motivo",
    )

    ruta = f"/sistema/lotes/{lote['idLote']}"
    ajeno = pedir(A, "GET", ruta)
    exigir(ajeno.status_code == 404, f"A pide el lote de B: {ajeno.status_code}")
    exigir(cargar(A, malas).status_code == 404, "A usa la definición de B")

    if buenas:
        correcciones = [
            {"numeroFila": len(buenas) + 1 + n, "datos": par}
            for n, par in enumerate(pares[-2:])
        ]
        corregido = pedir(B, "POST", f"{ruta}/reproceso", json={"filas": correcciones})
        final = corregido.json()
        exigir(
            corregido.status_code == 200
            and (final["aplicadas"], final["rechazadas"]) == (len(pares), 0),
            f"reproceso: {corregido.status_code}, {final.get('aplicadas')} aplicadas "
            f"de {len(pares)}",
        )
        repetido = cargar(B, pares).json()
        exigir(
            repetido.get("aplicadas") == 0
            and all(
                str(f["motivo"]).startswith("FILA_YA_APLICADA")
                for f in repetido["filas"]
            ),
            f"el lote repetido aplicó {repetido.get('aplicadas')} filas",
        )
        print(
            f"criterio #890: {len(buenas)} aplicadas y 2 rechazadas; corregidas quedan "
            f"{len(pares)}; repetido aplica 0"
        )
    else:
        print(f"aviso: #890 sin filas aplicables, solo {len(pares)} pares que abran")

    _programado(pedir, exigir, fallos)

    for fallo in fallos:
        print(f"fallo: {fallo}")
    return 1 if fallos else 0


def main() -> int:
    try:
        return _correr()
    except Exception as exc:  # noqa: BLE001 - log público: tipo y sitio, sin datos
        sitio = traceback.extract_tb(exc.__traceback__)[-1]
        print(f"fallo: {type(exc).__name__} en {sitio.name}:{sitio.lineno}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
