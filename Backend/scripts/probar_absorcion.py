"""PAR-I09.2 (#895) sobre SQL Server real: cargar los anexos y simular.

Como `scripts.probar_lotes`: aplicación y políticas reales, solo contra bases
`*_desechable` y con datos sintéticos. No imprime datos.

    python -m scripts.probar_absorcion
"""

import json
import re
import sys
import traceback
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import column, select, table, text
from sqlalchemy.exc import DBAPIError

from app.core.database.db import get_engine
from app.modules.aprobaciones.registro import Objetivo
from app.modules.cuentas.service import activar_si_corresponde
from app.modules.sistema.absorciones import confirmacion, service
from scripts.probar_fuga_api import A, B, _en, preparar

_CLIENTE = table(
    "Cliente",
    column("IdEntidad"),
    column("Identificacion"),
    column("Estado"),
    schema="Clientes",
)


def _datos() -> tuple[str, str, str, str] | None:
    """(identificación que ya existe, subproducto, su cuenta, cuenta deudora) de B."""
    with _en(B), get_engine("cooperativa").connect() as conn:
        existente = conn.execute(
            select(_CLIENTE.c.Identificacion)
            .where(_CLIENTE.c.IdEntidad == B, _CLIENTE.c.Estado == "Activo")
            .limit(1)
        ).scalar()
        subproducto = next(
            ((s, c) for s, c in service._subproductos(conn).items() if c), None
        )
        deudora = next(
            (c for c, n in service._cuentas_contables(conn).items() if n == "DEUDORA"),
            None,
        )
        conn.rollback()
    if not (existente and subproducto and deudora):
        return None
    return str(existente), subproducto[0], str(subproducto[1]), str(deudora)


def _cliente(n: int, identificacion: str) -> dict[str, Any]:
    return {
        "numeroAnterior": f"A-{n}",
        "identificacion": identificacion,
        "tipoDocumento": "P",
        "codigoPaisEmision": "ECU",
        "fechaVencimiento": "2035-01-01",
        "tipoCliente": "Natural",
        "nombres": "Persona",
        "apellidos": "Sintetica",
        "genero": "F",
        "estadoCivil": "Soltero",
        "fechaNacimiento": "1990-01-01",
        "codigoPaisNacionalidad": "ECU",
        "telefonoCelular": "0990000000",
        "email": f"absorbida{n}@example.com",
        "consentimientoDatos": "true",
        "esPEP": "NO",
        "idCiudad": "1",
        "calleDireccion": "Calle 1",
        "referenciaUbicacion": "Junto al parque",
    }


def _cortar(id_absorcion: int, exigir: Any) -> None:
    """Prepara en lotes de dos, intenta operar antes de tiempo y hace el corte."""
    with _en(B), get_engine("cooperativa").connect() as conn:
        agencia = conn.execute(
            text(
                "SELECT TOP (1) IdAgencia FROM Organizacion.Agencia WHERE Estado = 'A'"
            )
        ).scalar_one()
        actor = conn.execute(
            text("SELECT CreadoPor FROM Sistema.Absorcion WHERE IdAbsorcion = :id"),
            {"id": id_absorcion},
        ).scalar_one()
        conn.rollback()
        vueltas = 0
        while True:
            paso = confirmacion.preparar(
                conn, id_absorcion, 2, agencia, actor, "127.0.0.1"
            )
            vueltas += 1
            if not paso.pendientes or vueltas > 10:
                break
        exigir(
            paso.pendientes == 0 and vueltas > 1,
            f"preparación: quedan {paso.pendientes} tras {vueltas} lotes",
        )
        cuenta = conn.execute(
            text(
                "SELECT TOP (1) IdCuenta FROM Sistema.AbsorcionNumero "
                "WHERE IdAbsorcion = :id AND Tipo = 'CUENTA'"
            ),
            {"id": id_absorcion},
        ).scalar_one()
        try:
            activar_si_corresponde(conn, cuenta, Decimal(10), actor)
            exigir(False, "antes del corte una cuenta preparada admitió un depósito")
        except HTTPException as exc:
            detalle: Any = exc.detail
            exigir(
                detalle.get("code") == "CUENTA_EN_ABSORCION",
                f"depósito antes del corte: {detalle.get('code')}",
            )
        conn.rollback()
        with conn.begin():
            confirmacion.corte(
                conn,
                Objetivo(confirmacion.TIPO_OBJETIVO, str(id_absorcion), agencia),
                actor,
            )
        hecho = conn.execute(
            text(
                "SELECT (SELECT COUNT(*) FROM Sistema.AbsorcionCuadre "
                "WHERE IdAbsorcion = :id AND Diferencia = 0) AS cuadradas, "
                "(SELECT SUM(c.Saldo) FROM Cuentas.Cuenta AS c "
                "JOIN Sistema.AbsorcionNumero AS n ON n.IdCuenta = c.IdCuenta "
                "WHERE n.IdAbsorcion = :id AND c.Estado = 'Activa') AS saldo, "
                "(SELECT SUM(c.Saldo) FROM Cuentas.Cuenta AS c "
                "JOIN Sistema.AbsorcionNumero AS n ON n.IdCuenta = c.IdCuenta "
                "WHERE n.IdAbsorcion = :id AND c.Estado = 'Bloqueada') AS bloqueado, "
                "(SELECT TotalDebito FROM Contabilidad.AsientoContable "
                "WHERE ClaveEventoContable = :evento "
                "AND Estado = 'CONTABILIZADO') AS asiento"
            ),
            {"id": id_absorcion, "evento": f"ABSORCION:{id_absorcion}"},
        ).one()
        conn.rollback()
        exigir(
            (hecho.cuadradas, hecho.saldo, hecho.bloqueado, hecho.asiento)
            == (5, Decimal("400.40"), Decimal("100.10"), Decimal("500.50")),
            f"tras el corte: {hecho.cuadradas} cuadradas, activo {hecho.saldo}, "
            f"bloqueado {hecho.bloqueado}, asiento {hecho.asiento}",
        )


def _correr() -> int:
    pedir = preparar()
    datos = _datos()
    if datos is None:
        print("aviso: #895 sin cliente, subproducto contable o cuenta deudora en B")
        return 0
    existente, subproducto, pasivo, activo = datos
    fallos: list[str] = []

    def exigir(condicion: bool, que: str) -> None:
        if not condicion:
            fallos.append(que)

    creada = pedir(
        B,
        "POST",
        "/sistema/absorciones",
        json={
            "codigoOrigen": "ENSAYO895",
            "nombreOrigen": "Entidad sintética",
            "fechaCorte": "2026-01-31",
        },
    )
    if creada.status_code != 201:
        print(f"fallo: no se creó la absorción ({creada.json().get('code')})")
        return 1
    ruta = f"/sistema/absorciones/{creada.json()['idAbsorcion']}"
    mapa = [
        ("SUBPRODUCTO", "AHO", subproducto),
        ("CUENTA_CONTABLE", "PAS", pasivo),
        ("CUENTA_CONTABLE", "ACT", activo),
    ]
    guardado = pedir(
        B,
        "PUT",
        f"{ruta}/equivalencias",
        json={
            "equivalencias": [
                {"catalogo": c, "codigoOrigen": o, "codigoDestino": d}
                for c, o, d in mapa
            ]
        },
    )
    exigir(guardado.status_code == 200, f"equivalencias: {guardado.status_code}")

    def cargar(anexo: str, filas: list[dict[str, Any]]) -> None:
        r = pedir(
            B,
            "PUT",
            f"{ruta}/anexos/{anexo}",
            params={"formato": "JSON", "archivo": "e.json"},
            content=json.dumps(filas).encode(),
        )
        exigir(r.status_code == 200, f"anexo {anexo}: {r.status_code}")

    cargar(
        "CLIENTES",
        [_cliente(1, existente)] + [_cliente(n, f"SINT895{n}") for n in range(2, 6)],
    )
    cargar(
        "CUENTAS",
        [
            {
                "numeroAnterior": f"C-{n}",
                "clienteAnterior": f"A-{n}",
                "codigoSubProducto": "AHO",
                "saldo": "100.10",
                "estado": "BLOQUEADA" if n == 5 else "",
                "motivo": "Orden sintética" if n == 5 else "",
            }
            for n in range(1, 6)
        ],
    )

    def simular(deposito: str) -> dict[str, Any]:
        cargar(
            "BALANCE",
            [
                {"codigoCuenta": "PAS", "saldo": deposito},
                {"codigoCuenta": "ACT", "saldo": deposito},
            ],
        )
        return pedir(B, "GET", f"{ruta}/simulacion").json()

    cuadrada = simular("500.50")
    exigir(
        (cuadrada.get("nuevos"), cuadrada.get("unidos")) == (4, 1)
        and cuadrada.get("puedeConfirmar") is True,
        f"simulación: {cuadrada.get('nuevos')} nuevos, {cuadrada.get('unidos')} "
        f"unidos, confirmar {cuadrada.get('puedeConfirmar')}, "
        f"{sorted({h['motivo'] for h in cuadrada.get('hallazgos', [])})}",
    )
    con_centavo = simular("500.51")
    exigir(
        con_centavo.get("puedeConfirmar") is False,
        "con un centavo de diferencia dejaría confirmar",
    )
    simular("500.50")
    try:
        _cortar(int(ruta.rsplit("/", 1)[1]), exigir)
    except Exception as exc:  # noqa: BLE001 - se informa como fallo del ensayo
        sitio = traceback.extract_tb(exc.__traceback__)[-1]
        codigo = getattr(exc, "detail", None)
        codigo = codigo.get("code") if isinstance(codigo, dict) else ""
        exc = exc.__context__ if isinstance(exc.__context__, DBAPIError) else exc
        if isinstance(exc, DBAPIError):
            # Número de SQL Server y la sentencia del repositorio; sin valores
            numeros = re.findall(r"\((\d+)\) \(SQL", str(exc.orig))
            # Solo nombres de objetos: la restricción que rechazó
            numeros += re.findall(r'constraint "(\w+)"', str(exc.orig))
            codigo = f"{numeros} {' '.join(str(exc.statement).split())[:120]}"
        exigir(
            False, f"corte: {type(exc).__name__} {codigo} {sitio.name}:{sitio.lineno}"
        )
    ajeno = pedir(A, "GET", f"{ruta}/simulacion")
    exigir(ajeno.status_code == 404, f"A pide la absorción de B: {ajeno.status_code}")

    for fallo in fallos:
        print(f"fallo: {fallo}")
    if not fallos:
        print(
            "criterio #895: 5 socios con 1 existente dan 4 nuevos y cuadran; "
            "con 0,01 de diferencia no se puede confirmar; el corte deja saldos, "
            "cuadre y asiento"
        )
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
