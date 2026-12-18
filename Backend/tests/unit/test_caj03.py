"""CAJ-03 · POST /api/v1/caja/jornadas (pruebas sin BD)."""

import ast
import re
from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest
from pydantic import ValidationError
from sqlalchemy import Connection

from app.core.api.errors import problema
from app.core.database.db import seguridad
from app.core.security import auth as auth_mod
from app.modules.auth import service as auth_service
from app.modules.caja import service as caja_service
from app.modules.caja.router import router
from app.modules.caja.schemas import JornadaOpen
from tests.caja_contexto import (
    BASE,
    CAJA,
    ID_CAJERO,
    ID_SUPERVISOR,
    JORNADA,
    Contexto,
    code,
    crear_contexto,
)


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[Contexto]:
    contexto = crear_contexto(monkeypatch, router)
    contexto.app.dependency_overrides[seguridad] = lambda: MagicMock(spec=Connection)
    monkeypatch.setattr(
        auth_service.repository,
        "obtener_usuario",
        lambda _conn, _id, *, bloquear: (
            {
                "KeyUsuario": contexto.usuario.id_usuario,
                "Estado": "Activo",
            }
            if bloquear
            else None
        ),
    )
    monkeypatch.setattr(
        auth_service,
        "_membresia",
        lambda _key: SimpleNamespace(status="active", roles=[{"slug": "org-cajero"}]),
    )
    yield contexto


DIA = date(2026, 11, 4)


def preparar_apertura(ctx: Contexto) -> None:
    ctx.fake("obtener_caja_fisica", CAJA)
    ctx.fake("agencia_activa", True)
    ctx.fake("principal_institucional", "001", caja_service.agencias_repository)
    ctx.fake("jornada_abierta_de_usuario", None)
    ctx.fake("jornada_abierta_de_caja", None)
    ctx.fake("id_fecha_contable", 20261104)
    ctx.fake("bloquear_dia", None, caja_service.cierre_diario)
    ctx.fake("obtener_por_id", {"fecha": DIA}, caja_service.contabilidad_repo)
    ctx.fake("periodo_abierto", True, caja_service.contabilidad_repo)
    ctx.fake("exigir", None, caja_service.horario)
    ctx.fake("insertar_jornada", 55)
    ctx.fake("obtener_jornada", JORNADA)


@pytest.mark.parametrize(
    ("minimo", "inicial", "codigo"),
    [(6000, 100, "LIMITE_CAJA_INSUFICIENTE"), (100, 5001, "LIMITE_CAJA_EXCEDIDO")],
)
def test_apertura_valida_limites(ctx: Contexto, monkeypatch, minimo, inicial, codigo):
    preparar_apertura(ctx)
    monkeypatch.setattr(
        caja_service.limite_efectivo, "minimo_vigente", lambda *_: Decimal(minimo)
    )
    r = ctx.cliente.post(
        f"{BASE}/jornadas", json={"idCajaFisica": 3, "dineroInicial": inicial}
    )
    assert r.status_code == 409
    assert code(r) == codigo
    assert not ctx.llamadas["insertar_jornada"]


def test_apertura_anterior_sin_limite(ctx: Contexto):
    preparar_apertura(ctx)
    ctx.fake(
        "obtener_caja_fisica",
        {**CAJA, "LimiteEfectivoCaja": None, "RequiereLimiteApertura": None},
    )
    r = ctx.cliente.post(
        f"{BASE}/jornadas", json={"idCajaFisica": 3, "dineroInicial": 100}
    )
    assert r.status_code == 201, r.text


def test_caj03_abre_jornada(ctx: Contexto) -> None:
    preparar_apertura(ctx)
    r = ctx.cliente.post(
        f"{BASE}/jornadas", json={"idCajaFisica": 3, "dineroInicial": 100.5}
    )
    assert r.status_code == 201, r.text
    cuerpo = r.json()
    assert cuerpo["idJornadaCaja"] == 55
    assert cuerpo["estado"] == "ABIERTA"
    assert cuerpo["dineroInicial"] == 100.5
    assert cuerpo["fechaHoraApertura"].startswith("2026-11-04T08:30:00")
    # Cajero del vínculo interno y monto en Decimal exacto
    assert ctx.llamadas["insertar_jornada"] == [
        (ID_CAJERO, 3, "001", Decimal("100.5"), None)
    ]
    assert ctx.resultado_auditoria() == "Exitoso"
    assert ctx.eventos[-1].id_registro == "55"
    assert ctx.eventos[-1].usuario is None
    assert "user_01PRUEBA" in ctx.eventos[-1].descripcion


@pytest.mark.parametrize(
    ("cambio", "status", "codigo"),
    [
        (
            ("obtener_caja_fisica", {**CAJA, "LimiteEfectivoCaja": None}),
            409,
            "LIMITE_CAJA_PENDIENTE",
        ),
        (("obtener_caja_fisica", None), 422, "CAJA_FISICA_NO_ENCONTRADA"),
        (("agencia_activa", False), 409, "AGENCIA_NO_ACTIVA"),
        (
            ("jornada_abierta_de_usuario", JORNADA),
            409,
            "CAJERO_YA_TIENE_JORNADA_ABIERTA",
        ),
        (("jornada_abierta_de_caja", JORNADA), 409, "CAJA_EN_USO"),
        (("obtener_caja_fisica", {**CAJA, "Estado": False}), 409, "CAJA_INACTIVA"),
    ],
)
def test_caj03_reglas(
    ctx: Contexto, cambio: tuple[str, Any], status: int, codigo: str
) -> None:
    preparar_apertura(ctx)
    ctx.fake(*cambio)
    r = ctx.cliente.post(
        f"{BASE}/jornadas", json={"idCajaFisica": 3, "dineroInicial": 100}
    )
    assert r.status_code == status
    assert code(r) == codigo
    assert (
        "insertar_jornada" not in ctx.llamadas or not ctx.llamadas["insertar_jornada"]
    )
    assert ctx.resultado_auditoria() == "Fallido"
    assert codigo in ctx.eventos[-1].descripcion


@pytest.mark.parametrize("estado", ["EN_CIERRE", "CERRADO"])
def test_caj03_dia_contable_cerrado(ctx: Contexto, estado: str) -> None:
    preparar_apertura(ctx)
    ctx.fake("bloquear_dia", estado, caja_service.cierre_diario)
    r = ctx.cliente.post(
        f"{BASE}/jornadas", json={"idCajaFisica": 3, "dineroInicial": 100}
    )
    assert (r.status_code, code(r)) == (409, "DIA_CERRADO")
    assert ctx.llamadas["bloquear_dia"] == [(20261104,)]
    assert not ctx.llamadas["insertar_jornada"]
    assert ctx.resultado_auditoria() == "Fallido"


def test_caj03_periodo_contable_cerrado(ctx: Contexto) -> None:
    preparar_apertura(ctx)
    ctx.fake("periodo_abierto", False, caja_service.contabilidad_repo)
    r = ctx.cliente.post(
        f"{BASE}/jornadas", json={"idCajaFisica": 3, "dineroInicial": 100}
    )
    assert (r.status_code, code(r)) == (409, "PERIODO_CERRADO")
    assert not ctx.llamadas["insertar_jornada"]


def test_caj03_fuera_de_horario(ctx: Contexto, monkeypatch: pytest.MonkeyPatch) -> None:
    preparar_apertura(ctx)
    ahora = datetime(2026, 11, 3, 20, 15)
    monkeypatch.setattr(caja_service, "ahora_ecuador", lambda: ahora)
    exigir = Mock(side_effect=problema(409, "FUERA_DE_HORARIO", "Prueba."))
    monkeypatch.setattr(caja_service.horario, "exigir", exigir)
    r = ctx.cliente.post(
        f"{BASE}/jornadas", json={"idCajaFisica": 3, "dineroInicial": 100}
    )
    assert (r.status_code, code(r)) == (409, "FUERA_DE_HORARIO")
    # El horario usa la hora real; la fecha contable resuelta es la del día siguiente.
    assert exigir.call_args.args[1:] == ("001", ahora)
    assert ctx.llamadas["bloquear_dia"] == [(20261104,)]
    assert not ctx.llamadas["insertar_jornada"]
    assert ctx.resultado_auditoria() == "Fallido"


def test_el_horario_solo_se_exige_al_abrir() -> None:
    """Cuadre, devolución final y cierre no dependen del horario de atención."""
    usos = [
        f"{archivo.stem}.{f.name}"
        for archivo in Path(caja_service.__file__).parent.glob("*.py")
        for f in ast.walk(ast.parse(archivo.read_text(encoding="utf-8")))
        if isinstance(f, ast.FunctionDef) and "horario.exigir" in ast.unparse(f)
    ]
    assert usos == ["service.abrir_jornada"]


def test_caj03_sin_vinculo_interno_falla_cerrado(ctx: Contexto) -> None:
    preparar_apertura(ctx)
    ctx.id_interno = None
    r = ctx.cliente.post(
        f"{BASE}/jornadas", json={"idCajaFisica": 3, "dineroInicial": 100}
    )
    assert r.status_code == 403
    assert code(r) == "USUARIO_INTERNO_NO_VINCULADO"
    assert not ctx.llamadas["insertar_jornada"]
    assert ctx.resultado_auditoria() == "Fallido"


def test_caj03_revalida_rol_despues_de_bloquear_usuario(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    preparar_apertura(ctx)
    monkeypatch.setattr(
        auth_service,
        "_membresia",
        lambda _key: SimpleNamespace(status="active", roles=[{"slug": "org-asesor"}]),
    )
    r = ctx.cliente.post(
        f"{BASE}/jornadas", json={"idCajaFisica": 3, "dineroInicial": 100}
    )
    assert r.status_code == 403
    assert code(r) == "SIN_PERMISO"
    assert not ctx.llamadas["insertar_jornada"]
    ctx.conn.begin.assert_not_called()


@pytest.mark.parametrize(
    ("principal", "status", "detalle"),
    [
        ("001", 201, None),
        ("002", 409, "La caja no pertenece a su agencia principal vigente."),
        (None, 409, "No tiene una agencia principal vigente asignada."),
    ],
)
def test_caj03_exige_la_agencia_principal_institucional(
    ctx: Contexto, principal: str | None, status: int, detalle: str | None
) -> None:
    preparar_apertura(ctx)
    ctx.fake("principal_institucional", principal, caja_service.agencias_repository)
    r = ctx.cliente.post(
        f"{BASE}/jornadas", json={"idCajaFisica": 3, "dineroInicial": 100}
    )
    assert r.status_code == status, r.text
    # La consulta es por el cajero del vínculo interno, nunca por un dato del cliente
    assert ctx.llamadas["principal_institucional"] == [(ID_CAJERO,)]
    if detalle:
        assert code(r) == "CAJERO_NO_ASIGNADO_A_AGENCIA"
        assert r.json()["detail"] == detalle
        assert not ctx.llamadas["insertar_jornada"]
        assert ctx.resultado_auditoria() == "Fallido"


def test_caj03_compara_la_agencia_de_la_caja_sin_espacios(ctx: Contexto) -> None:
    preparar_apertura(ctx)
    ctx.fake("obtener_caja_fisica", {**CAJA, "IdAgencia": "001 "})
    r = ctx.cliente.post(
        f"{BASE}/jornadas", json={"idCajaFisica": 3, "dineroInicial": 100}
    )
    assert r.status_code == 201, r.text


def test_ningun_modulo_lee_ni_escribe_la_tabla_historica_de_asignaciones() -> None:
    # Caja.CajerosAsignadosAgencia se conserva como historia; E1-04 es la única fuente
    sql = re.compile(
        r"(FROM|JOIN|INTO|UPDATE|DELETE)\s+(\w+\.)?CajerosAsignadosAgencia",
        re.IGNORECASE,
    )
    app_dir = Path(caja_service.__file__).parents[2]
    usos = [
        str(ruta.relative_to(app_dir))
        for ruta in app_dir.rglob("*.py")
        if sql.search(ruta.read_text(encoding="utf-8"))
    ]
    assert usos == []


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"idCajaFisica": 3, "dineroInicial": -1},
        {"idCajaFisica": 3, "dineroInicial": 1.005},
        {"idCajaFisica": 0, "dineroInicial": 1},
        {"idCajaFisica": 3, "dineroInicial": 1, "idUsuario": 99},
        {"idCajaFisica": 3, "dineroInicial": 1, "observacion": "x" * 501},
        {"idCajaFisica": 3},
    ],
)
def test_caj03_validacion_400(ctx: Contexto, cuerpo: dict[str, Any]) -> None:
    r = ctx.cliente.post(f"{BASE}/jornadas", json=cuerpo)
    assert r.status_code == 400
    assert code(r) == "DATOS_INVALIDOS"
    assert r.json()["errors"]


def test_caj03_json_mal_formado_400(ctx: Contexto) -> None:
    r = ctx.cliente.post(
        f"{BASE}/jornadas",
        content=b"{no-json",
        headers={"content-type": "application/json"},
    )
    assert r.status_code == 400


def test_caj03_rol_supervisor_403(ctx: Contexto) -> None:
    ctx.como("SUPERVISOR", id_interno=ID_SUPERVISOR)
    r = ctx.cliente.post(
        f"{BASE}/jornadas", json={"idCajaFisica": 3, "dineroInicial": 1}
    )
    assert r.status_code == 403


def test_caj03_csrf_origen_no_permitido_403(
    ctx: Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx.sin_sesion()
    monkeypatch.setattr(auth_mod, "get_frontend_url", lambda: "https://fe.example")
    r = ctx.cliente.post(
        f"{BASE}/jornadas",
        json={"idCajaFisica": 3, "dineroInicial": 1},
        headers={"Origin": "https://malicioso.example"},
    )
    assert r.status_code == 403
    assert code(r) == "ORIGEN_NO_PERMITIDO"


def test_caj03_error_interno_revierte_y_no_filtra_detalle(ctx: Contexto) -> None:
    preparar_apertura(ctx)
    ctx.fake("insertar_jornada", RuntimeError("detalle interno"))
    r = ctx.cliente.post(
        f"{BASE}/jornadas", json={"idCajaFisica": 3, "dineroInicial": 1}
    )
    assert r.status_code == 500
    assert code(r) == "ERROR_INTERNO"
    assert "detalle interno" not in r.text
    # La transacción salió con la excepción: SQLAlchemy hace rollback
    tipo_exc = ctx.conn.begin.return_value.__exit__.call_args.args[0]
    assert tipo_exc is RuntimeError


def test_montos_con_mas_de_dos_decimales_se_rechazan() -> None:
    with pytest.raises(ValidationError):
        JornadaOpen.model_validate({"idCajaFisica": 1, "dineroInicial": "1.001"})
    datos = JornadaOpen.model_validate({"idCajaFisica": 1, "dineroInicial": 0.1})
    assert datos.dinero_inicial == Decimal("0.1")
