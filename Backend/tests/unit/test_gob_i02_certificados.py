"""GOB-I02 · Motivo, tope por cliente, libro de certificados y verificación pública.

El libro corre sobre SQLite para probar sus consultas de verdad. Los bloqueos, las políticas
de fila y las migraciones se prueban en tests/integration/test_gob_i02_certificados_sql.py.
"""

import re
from collections.abc import Iterator
from contextlib import nullcontext
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, event, select, text
from sqlalchemy.pool import StaticPool

from app.core.database import entidad
from app.core.pdf.institucion import Institucion
from app.main import app
from app.modules.caja import aportes as caja_aportes
from app.modules.caja.schemas import AporteVentanilla, peticion_estable
from app.modules.catalogos.oficiales import Fila, Lote, _aplicar_edicion
from app.modules.catalogos.oficiales import validar_edicion as edicion_oficial
from app.modules.cuentas import aportes, certificados_libro
from app.modules.cuentas import aportes_repository as repo
from app.modules.verificacion import codigos, service
from tests.sesion import usuario_con_roles

HOY = date(2026, 12, 29)
CEDULA = "1710034065"  # dato-sintetico
RUTA = "/api/v1/verificacion/documentos"
MIGRACION = (
    Path(__file__).resolve().parents[2]
    / "migrations/cooperativa/202612301200_gob_i02_certificados.up.sql"
)
MOTIVOS = {
    "NS": "Nuevos socios o clientes",
    "CA": "Aumentos",
    "CD": "Disminución",
    "PE": "Por exclusión",
    "PF": "Por fallecimiento",
    "RV": "Retiro voluntario",
    "PJ": "Pérdida de personería jurídica",
}
_TABLAS = (
    "CREATE TABLE Catalogo.EdicionOficial (Catalogo, VigenciaDesde, VigenciaHasta)",
    "CREATE TABLE Catalogo.ValorOficial (Catalogo, VigenciaDesde, Codigo, Nombre)",
    "INSERT INTO Catalogo.EdicionOficial VALUES ('seps-tabla-33','2026-01-15',NULL)",
    (
        "CREATE TABLE Clientes.Cliente (IdCliente, IdEntidad, Identificacion, Nombres,"
        " Apellidos, RazonSocial)"
    ),
    (
        f"INSERT INTO Clientes.Cliente VALUES (100,1,'{CEDULA}','Ana','Prueba',NULL),"
        f" (100,2,'{CEDULA}','Otra','Persona',NULL)"
    ),
    (
        "CREATE TABLE Cuentas.CertificadoAportacion (IdCertificado INTEGER PRIMARY KEY,"
        " IdEntidad, Numero, IdCuenta, IdCliente, IdTransaccion, Motivo, Monto,"
        " FechaEmision, Estado, Huella, UNIQUE(IdEntidad, Numero),"
        " UNIQUE(IdEntidad, IdTransaccion))"
    ),
    (
        "CREATE TABLE Cuentas.CertificadoMovimiento (IdMovimiento INTEGER PRIMARY KEY,"
        " IdEntidad, IdCertificado, Tipo, Motivo, IdTransaccion,"
        " FechaUtc DEFAULT '2026-12-29 10:00:00.000000')"
    ),
    (
        "CREATE TABLE Seguridad.CodigoVerificacion (IdEntidad, HashCodigo, Tipo,"
        " IdDocumento)"
    ),
)


def _codigo(error: HTTPException) -> str:
    return cast(dict[str, str], error.detail)["code"]


@pytest.fixture
def motor(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    motor = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(motor, "connect")
    def _esquemas(dbapi, _registro):
        for esquema in ("Catalogo", "Clientes", "Cuentas", "Seguridad"):
            dbapi.execute(f"ATTACH ':memory:' AS {esquema}")

    with motor.begin() as conn:
        for sentencia in _TABLAS:
            conn.exec_driver_sql(sentencia)
        for codigo, nombre in MOTIVOS.items():
            conn.exec_driver_sql(
                "INSERT INTO Catalogo.ValorOficial VALUES"
                " ('seps-tabla-33','2026-01-15',?,?)",
                (codigo, nombre),
            )
    monkeypatch.setattr(service, "get_engine", lambda _: motor)
    monkeypatch.setattr(
        service, "entidades_activas", lambda: [entidad.Entidad(1), entidad.Entidad(2)]
    )
    for modulo in (service, certificados_libro):
        monkeypatch.setattr(
            modulo, "institucion_actual", lambda _: Institucion("Cooperativa Prueba")
        )
    monkeypatch.setattr(repo, "cuenta", Mock(return_value={"IdCuenta": 501}))
    yield motor
    motor.dispose()


def _emitir(
    motor: Engine, transaccion: int, *, numero_entidad: int = 1, motivo: str = "NS"
) -> certificados_libro.CertificadoEmitido:
    with entidad.en_entidad(entidad.Entidad(numero_entidad)), motor.begin() as conn:
        return certificados_libro.emitir(
            conn,
            id_cuenta=501,
            id_cliente=100,
            id_transaccion=transaccion,
            motivo=motivo,
            monto=Decimal("20.00"),
            fecha=HOY,
        )


def _codigo_nuevo(motor: Engine, id_certificado: int, numero_entidad: int = 1) -> str:
    with entidad.en_entidad(entidad.Entidad(numero_entidad)), motor.begin() as conn:
        return codigos.emitir(conn, certificados_libro.TIPO_DOCUMENTO, id_certificado)


def _estados(motor: Engine) -> list[str]:
    with motor.connect() as conn:
        tabla = certificados_libro.CERTIFICADO
        return list(conn.execute(select(tabla.c.Estado)).scalars())


# --- Motivo y tope ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("total", "motivo"), [("0.00", "NS"), ("0.01", "CA"), ("500.00", "CA")]
)
def test_el_servidor_decide_el_motivo(total, motivo):
    assert aportes.motivo_aporte(Decimal(total)) == motivo


@pytest.fixture
def cuenta_vacia(monkeypatch):
    """Segunda cuenta del cliente, sin saldo; sus otras cuentas suman 100."""
    fila = {
        "IdCuenta": 502,
        "IdCliente": 100,
        "Estado": "PendienteDeposito",
        "EstadoCliente": "Activo",
        "ProductoActivo": True,
        "Saldo": Decimal("0.00"),
        "MontoAperturaAplicado": Decimal("20.00"),
    }
    leer = Mock(return_value=fila)
    monkeypatch.setattr(repo, "cuenta", leer)
    monkeypatch.setattr(repo, "redencion", Mock(return_value=None))
    total = Mock(return_value=Decimal("100.00"))
    monkeypatch.setattr(repo, "total_aportes_cliente", total)
    monkeypatch.setattr(aportes, "_tope", Mock(return_value=Decimal("150.00")))
    return leer, total


def test_el_tope_suma_todas_las_cuentas_del_cliente(cuenta_vacia):
    leer, total = cuenta_vacia
    conn = MagicMock(spec=Connection)
    validado = aportes.validar_aporte(conn, 502, "001", Decimal("50.00"), HOY)
    assert validado == aportes.AporteValidado(100, "CA")
    with pytest.raises(HTTPException) as error:
        aportes.validar_aporte(conn, 502, "001", Decimal("50.01"), HOY)
    assert _codigo(error.value) == "TOPE_APORTES_EXCEDIDO"
    # El total se lee con el cliente ya bloqueado: el segundo aporte simultáneo lo ve
    assert leer.call_args.kwargs == {"bloquear_titular": True}
    total.assert_called_with(conn, 100)


def test_el_total_del_cliente_se_consulta_en_su_entidad():
    conn = MagicMock(spec=Connection)
    conn.execute.return_value.scalar.return_value = None
    with entidad.en_entidad(entidad.Entidad(2)):
        assert repo.total_aportes_cliente(conn, 100) == Decimal("0.00")
    sentencia = conn.execute.call_args.args[0].compile()
    assert "sum(" in str(sentencia)
    assert set(sentencia.params.values()) == {2, 100, "APO001-STD"}


@pytest.mark.parametrize(
    ("configurado", "tope"), [("3", "30.00"), ("5", "50.00"), ("80", "50.00")]
)
def test_un_porcentaje_mayor_al_cinco_no_amplia_el_tope(monkeypatch, configurado, tope):
    monkeypatch.setattr(repo, "cierre_anterior", Mock(return_value=(2026, 11)))
    monkeypatch.setattr(
        aportes, "_capital_referencia", Mock(return_value=Decimal(1000))
    )
    monkeypatch.setattr(
        aportes.general, "valor", Mock(return_value=Decimal(configurado))
    )
    assert aportes._tope(MagicMock(), HOY, anual=False) == Decimal(tope)


@pytest.mark.parametrize(
    ("capital", "exento", "estado"),
    [
        ("200000.00", False, "SUFICIENTE"),
        ("199999.99", False, "BAJO_MINIMO"),
        ("199999.99", True, "EXENTO"),
        (None, False, "SIN_DATOS"),
    ],
)
def test_alerta_de_capital(monkeypatch, capital, exento, estado):
    valores = {
        "CTA_CAPITAL_SOCIAL_MINIMO": Decimal(200000),
        "CTA_CAPITAL_MINIMO_EXENTO": exento,
    }
    monkeypatch.setattr(aportes.general, "valor", lambda _c, clave, _f: valores[clave])
    referencia = Decimal(capital) if capital else None
    monkeypatch.setattr(aportes, "_capital_referencia", Mock(return_value=referencia))
    resultado = aportes.capital_social(MagicMock(), HOY)
    assert resultado is not None
    assert resultado.estado == estado


def test_sin_configurar_el_capital_minimo_no_hay_alerta(monkeypatch):
    falta = HTTPException(404, {"code": "PARAMETRO_NO_ENCONTRADO"})
    monkeypatch.setattr(aportes.general, "valor", Mock(side_effect=falta))
    assert aportes.capital_social(MagicMock(), HOY) is None


CUERPO = {
    "idCuenta": 3,
    "monto": "60.00",
    "registroUnico": "GOBI02000001",
    "desglose": [{"idDenominacion": 1, "cantidad": 3}],
}


def test_sin_motivo_la_peticion_conserva_su_huella():
    sin = peticion_estable(AporteVentanilla.model_validate(CUERPO))
    assert "motivo" not in sin
    con = peticion_estable(AporteVentanilla.model_validate({**CUERPO, "motivo": "CA"}))
    assert con == {**sin, "motivo": "CA"}


@pytest.mark.parametrize(
    ("enviado", "pasa"), [(None, True), ("CA", True), ("NS", False)]
)
def test_un_motivo_que_no_corresponde_se_rechaza(enviado, pasa):
    datos = AporteVentanilla.model_validate({**CUERPO, "motivo": enviado})
    adaptador = caja_aportes.AdaptadorAporte(
        MagicMock(),
        usuario_con_roles("CAJERO"),
        7,
        55,
        datos,
        caja_aportes.TIPO,
        b"",
        "",
    )
    validado = aportes.AporteValidado(100, "CA")
    if pasa:
        adaptador._exigir_motivo(validado)
        return
    with pytest.raises(HTTPException) as error:
        adaptador._exigir_motivo(validado)
    assert _codigo(error.value) == "MOTIVO_NO_CORRESPONDE"


# --- Libro --------------------------------------------------------------------------


def test_numeracion_correlativa_por_entidad(motor):
    assert _emitir(motor, 1).numero == "CA-00000001"
    assert _emitir(motor, 2, motivo="CA").numero == "CA-00000002"
    assert _emitir(motor, 1, numero_entidad=2).numero == "CA-00000001"


def test_sin_catalogo_oficial_no_se_emite(motor):
    with motor.begin() as conn:
        conn.exec_driver_sql("DELETE FROM Catalogo.ValorOficial")
    with pytest.raises(HTTPException) as error:
        _emitir(motor, 1)
    assert _codigo(error.value) == "MOTIVOS_APORTACION_NO_DISPONIBLES"
    assert _estados(motor) == []


def test_emitir_exige_la_transaccion_del_aporte():
    conn = MagicMock(spec=Connection)
    conn.in_transaction.return_value = False
    with pytest.raises(RuntimeError):
        certificados_libro.anular(conn, 1, 2)


def test_historial_de_anulacion_y_redencion(motor):
    _emitir(motor, 1)
    _emitir(motor, 2, motivo="CA")
    ajeno = _emitir(motor, 3, numero_entidad=2)
    usuario = usuario_con_roles("CAJERO")
    with entidad.en_entidad(entidad.Entidad(1)):
        with motor.begin() as conn:
            assert certificados_libro.anular(conn, 1, 90) == 1
            # Un aporte anterior al libro no tiene certificado
            assert certificados_libro.anular(conn, 77, 91) == 0
            assert certificados_libro.redimir(conn, 501, "RetiroVoluntario", 92) == 1
        with motor.connect() as conn:
            libro = certificados_libro.listar(conn, usuario, 501)
    assert [
        (c.numero, c.estado, [(m.tipo, m.motivo) for m in c.movimientos]) for c in libro
    ] == [
        ("CA-00000002", "REDIMIDO", [("EMISION", "CA"), ("REDENCION", "RV")]),
        ("CA-00000001", "ANULADO", [("EMISION", "NS"), ("ANULACION", None)]),
    ]
    # La otra cooperativa tiene la misma cuenta y no cambió
    assert _estados(motor)[ajeno.id_certificado - 1] == "VIGENTE"


@pytest.mark.parametrize("completo", [True, False])
def test_solo_el_pago_completo_redime(monkeypatch, completo):
    monkeypatch.setattr(repo, "registrar_pago", Mock())
    pagado = Decimal("100.00") if completo else Decimal("40.00")
    fila = {
        "Causa": "Exclusion",
        "MontoNeto": Decimal("100.00"),
        "MontoPagado": pagado,
    }
    monkeypatch.setattr(repo, "redencion", Mock(return_value=fila))
    redimir = Mock()
    monkeypatch.setattr(certificados_libro, "redimir", redimir)
    conn = MagicMock(spec=Connection)
    pago = aportes.PagoRedencion(17, 501, 100, 9, 2026, False, Decimal("40.00"))
    aportes.confirmar_pago(conn, pago, 9)
    if completo:
        redimir.assert_called_once_with(conn, 501, "Exclusion", 9)
    else:
        redimir.assert_not_called()


# --- Copia y verificación pública ---------------------------------------------------


def _copia(motor, monkeypatch, id_certificado: int, cuenta: int = 501) -> bytes:
    registro = MagicMock()
    monkeypatch.setattr(
        certificados_libro, "auditar", Mock(return_value=nullcontext(registro))
    )
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        pdf, _ = certificados_libro.emitir_copia(
            conn, usuario_con_roles("CAJERO"), cuenta, id_certificado, "10.0.0.1"
        )
    registro.confirmar.assert_called_once()
    return pdf


# REQ cruce K-DAT-06
def test_un_aporte_de_veinte_se_verifica_con_su_codigo(motor, monkeypatch, caplog):
    emitido = _emitir(motor, 1)
    vistos: list[str] = []
    original = codigos.emitir
    monkeypatch.setattr(
        codigos, "emitir", lambda *a: vistos.append(original(*a)) or vistos[-1]
    )
    assert _copia(motor, monkeypatch, emitido.id_certificado).startswith(b"%PDF")
    codigo = vistos[0]
    assert re.fullmatch(r"[0-9A-F]{32}", codigo)
    with motor.connect() as conn:
        guardado = conn.exec_driver_sql(
            "SELECT HashCodigo FROM Seguridad.CodigoVerificacion"
        ).scalar_one()
    assert codigo.encode() not in bytes(guardado)

    # Como se imprime: en grupos, y sin distinguir mayúsculas
    escrito = codigos.agrupar(codigo).lower()
    respuesta = TestClient(app).post(RUTA, json={"codigo": escrito})
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.headers["cache-control"] == "no-store"
    assert respuesta.json() == {
        "tipo": "CERTIFICADO_APORTACION",
        "nombre": "Certificado de aportación",
        "entidad": "Cooperativa Prueba",
        "fecha": "2026-12-29",
        "estado": "VIGENTE",
        "valido": True,
        "campos": [
            {"codigo": "numero", "etiqueta": "Número", "valor": "CA-00000001"},
            {"codigo": "monto", "etiqueta": "Valor del aporte", "valor": "USD 20.00"},
            {
                "codigo": "identificacion",
                "etiqueta": "Identificación del titular",
                "valor": "******4065",
            },
        ],
    }
    assert codigo.lower() not in caplog.text.lower()


def test_todo_codigo_invalido_responde_lo_mismo(motor):
    _emitir(motor, 1)
    cuerpos = []
    for codigo in ("", "hola", "0" * 32, "' OR 1=1 --"):
        respuesta = TestClient(app).post(RUTA, json={"codigo": codigo})
        assert respuesta.status_code == 404
        cuerpo = respuesta.json()
        cuerpo.pop("traceId")
        cuerpos.append(cuerpo)
    assert cuerpos[0]["code"] == "CODIGO_NO_VALIDO"
    assert all(c == cuerpos[0] for c in cuerpos)


def test_un_certificado_anulado_no_es_valido_ni_se_copia(motor, monkeypatch):
    emitido = _emitir(motor, 1)
    codigo = _codigo_nuevo(motor, emitido.id_certificado)
    with entidad.en_entidad(entidad.Entidad(1)), motor.begin() as conn:
        certificados_libro.anular(conn, 1, 90)
    documento = service.verificar(codigo)
    assert (documento.valido, documento.estado) == (False, "ANULADO")
    with pytest.raises(HTTPException) as error:
        _copia(motor, monkeypatch, emitido.id_certificado)
    assert _codigo(error.value) == "CERTIFICADO_NO_VIGENTE"


def test_un_contenido_alterado_no_se_verifica(motor, monkeypatch):
    emitido = _emitir(motor, 1)
    codigo = _codigo_nuevo(motor, emitido.id_certificado)
    with motor.begin() as conn:
        conn.execute(text("UPDATE Cuentas.CertificadoAportacion SET Monto=9000"))
    with pytest.raises(HTTPException) as error:
        service.verificar(codigo)
    assert _codigo(error.value) == "CODIGO_NO_VALIDO"
    with pytest.raises(HTTPException) as error:
        _copia(motor, monkeypatch, emitido.id_certificado)
    assert _codigo(error.value) == "CERTIFICADO_ALTERADO"


def test_no_se_copia_el_certificado_de_otra_cuenta_o_cooperativa(motor, monkeypatch):
    propio = _emitir(motor, 1)
    ajeno = _emitir(motor, 1, numero_entidad=2)
    for id_, cuenta in ((propio.id_certificado, 999), (ajeno.id_certificado, 501)):
        with pytest.raises(HTTPException) as error:
            _copia(motor, monkeypatch, id_, cuenta)
        assert _codigo(error.value) == "CERTIFICADO_NO_ENCONTRADO"


def test_una_entidad_inactiva_no_verifica(motor, monkeypatch):
    emitido = _emitir(motor, 1, numero_entidad=2)
    codigo = _codigo_nuevo(motor, emitido.id_certificado, 2)
    assert service.verificar(codigo).valido
    monkeypatch.setattr(service, "entidades_activas", lambda: [entidad.Entidad(1)])
    with pytest.raises(HTTPException) as error:
        service.verificar(codigo)
    assert _codigo(error.value) == "CODIGO_NO_VALIDO"


def test_la_verificacion_tiene_limite_propio(motor):
    cliente = TestClient(app)
    estados = [cliente.post(RUTA, json={"codigo": "x"}).status_code for _ in range(400)]
    limite = estados.index(429)
    assert set(estados[:limite]) == {404}
    assert set(estados[limite:]) == {429}
    # Agotarlo no bloquea lo sensible de una agencia con la misma IP
    assert cliente.post("/api/v1/atm/auth", json={}).status_code != 429


# --- Migración ----------------------------------------------------------------------


def test_la_edicion_sembrada_es_la_que_publicaria_el_catalogo():
    """Misma huella: volver a cargar la tabla 33 por /catalogos/oficiales no la duplica."""
    sql = MIGRACION.read_text(encoding="utf-8")
    sembrados = dict(re.findall(r"'20260115', '(\w\w)', N'([^']+)'\)", sql))
    assert sembrados == MOTIVOS
    fuente = re.search(r"N'(https://www\.seps[^']+)'", sql)
    huella = re.search(r"0x([0-9A-F]{64})", sql)
    assert fuente and huella
    lote = Lote(
        edicion=edicion_oficial("seps-tabla-33", "33.0", fuente[1], date(2026, 1, 15)),
        filas=[
            Fila(fila=i, codigo=c, nombre=n) for i, (c, n) in enumerate(MOTIVOS.items())
        ],
    )
    conn = MagicMock(spec=Connection)
    conn.execute.return_value.scalar.side_effect = [
        date(2026, 1, 15),
        bytes.fromhex(huella[1]),
    ]
    assert _aplicar_edicion(conn, lote) is False
