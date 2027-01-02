from contextlib import nullcontext
from datetime import date, timedelta
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.modules.clientes import representacion_empresarial
from app.modules.clientes.representacion_empresarial import (
    ConsentimientoEmpresarial,
    ConstanciaFirma,
    ReglaRepresentacion,
    RepresentanteAcreditado,
    RespaldoRepresentacion,
    validar_firmas,
)
from app.modules.cuentas import autorizados
from app.modules.cuentas import service as cuentas
from app.modules.cuentas.schemas import AutorizadoCuentaCreate, CuentaPendienteCreate

INICIO = date(2026, 11, 1)
HOY = date(2026, 12, 2)
NOMBRAMIENTO = RespaldoRepresentacion(tipo="Nombramiento", referencia="QA-NOM-v1")
CONSENTIMIENTO = RespaldoRepresentacion(tipo="Consentimiento", referencia="QA-CONS-v1")


@pytest.fixture
def regla():
    return ReglaRepresentacion(
        fecha_efectiva=INICIO,
        representantes=[
            RepresentanteAcreditado(
                id_cliente=persona,
                cargo="Representante",
                respaldo=NOMBRAMIENTO,
                fecha_nombramiento=INICIO,
            )
            for persona in (1, 2, 3)
        ],
        minimo_firmantes=2,
        obligatorios=[1],
    )


def consentimiento(*firmantes: int) -> ConsentimientoEmpresarial:
    return ConsentimientoEmpresarial(
        version_texto="QA-v1",
        firmas=[
            ConstanciaFirma(
                id_firmante=persona, fecha_firma=HOY, respaldo=CONSENTIMIENTO
            )
            for persona in firmantes
        ],
    )


def test_dos_firmantes_pueden_compartir_un_respaldo(regla):
    validar_firmas(regla, consentimiento(1, 3), HOY)


@pytest.mark.parametrize(
    ("firmantes", "codigo"),
    [
        ((2, 3), "FIRMA_OBLIGATORIA_FALTANTE"),
        ((1, 1), "FIRMA_NO_VALIDA"),
        ((1, 4), "FIRMA_NO_VALIDA"),
        ((1,), "FIRMAS_INSUFICIENTES"),
    ],
)
def test_rechaza_constancias_insuficientes_o_invalidas(regla, firmantes, codigo):
    with pytest.raises(HTTPException) as error:
        validar_firmas(regla, consentimiento(*firmantes), HOY)
    assert error.value.status_code == 422
    assert codigo_error(error.value.detail) == codigo


def test_periodo_terminado_requiere_respaldo_de_continuidad(regla):
    laura = regla.representantes[0]
    laura.fin_periodo = INICIO

    with pytest.raises(HTTPException) as error:
        validar_firmas(regla, consentimiento(1, 2), HOY)
    assert codigo_error(error.value.detail) == "FIRMA_NO_VALIDA"

    laura.respaldo_continuidad = NOMBRAMIENTO
    validar_firmas(regla, consentimiento(1, 2), HOY)


def test_guardado_vincula_constancias_y_deja_el_commit_al_alta(regla, monkeypatch):
    validar_persona = Mock()
    monkeypatch.setattr(
        representacion_empresarial, "validar_persona_relacionada", validar_persona
    )
    conn = Mock()
    conn.execute.return_value.scalar_one.return_value = 5

    version = representacion_empresarial.guardar_representacion_inicial(
        conn,
        id_cliente=10,
        regla=regla,
        consentimiento=consentimiento(1, 3),
        actor=20,
        fecha=HOY,
    )

    assert version == 5
    assert validar_persona.call_count == 3
    _, miembros, firmas = [llamada.args[1] for llamada in conn.execute.call_args_list]
    assert [miembro["persona"] for miembro in miembros if miembro["obligatorio"]] == [1]
    assert {(firma["version"], firma["firmante"]) for firma in firmas} == {
        (5, 1),
        (5, 3),
    }
    assert {firma["respaldo"] for firma in firmas} == {"QA-CONS-v1"}
    assert all(firma["actor"] == 20 for firma in firmas)
    conn.commit.assert_not_called()


def test_guardado_sin_firma_obligatoria_no_escribe(regla):
    conn = Mock()
    with pytest.raises(HTTPException) as error:
        representacion_empresarial.guardar_representacion_inicial(
            conn,
            id_cliente=10,
            regla=regla,
            consentimiento=consentimiento(2, 3),
            actor=20,
            fecha=HOY,
        )
    assert codigo_error(error.value.detail) == "FIRMA_OBLIGATORIA_FALTANTE"
    conn.execute.assert_not_called()


@pytest.mark.parametrize("minimo", [None, 1, 2])
def test_puerta_de_cuentas_no_usa_el_consentimiento_como_autorizacion(minimo):
    conn = Mock()
    conn.execute.return_value.one_or_none.return_value = (
        None if minimo is None else Mock(IdVersion=5, MinimoFirmantes=minimo)
    )
    if minimo == 2:
        with pytest.raises(HTTPException) as error:
            representacion_empresarial.verificar_apertura_empresarial(conn, 42, HOY)
        assert (
            codigo_error(error.value.detail) == "APERTURA_FIRMA_CONJUNTA_NO_VERIFICABLE"
        )
    else:
        representacion_empresarial.verificar_apertura_empresarial(conn, 42, HOY)
    assert conn.execute.call_count == 1
    conn.commit.assert_not_called()


def test_relevo_cierra_la_version_anterior_y_no_altera_las_constancias(
    regla, monkeypatch
):
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = 1
    conn.execute.return_value.first.return_value = Mock(IdVersion=5, FechaInicio=INICIO)
    insertar = Mock(return_value=6)
    monkeypatch.setattr(representacion_empresarial, "insertar_version", insertar)
    cambio = representacion_empresarial.CambioRepresentacion(
        **regla.model_dump(exclude={"fecha_efectiva"}),
        fecha_efectiva=HOY,
        id_version_anterior=5,
    )
    assert (
        representacion_empresarial.cambiar_version(conn, 42, "001", cambio, 7, HOY) == 6
    )
    sentencia, parametros = conn.execute.call_args.args
    assert "UPDATE Clientes.RepresentacionEmpresarial" in str(sentencia)
    assert parametros == {"fin": HOY - timedelta(days=1), "version": 5}
    assert all(
        "ConsentimientoEmpresarial" not in str(c.args[0])
        for c in conn.execute.call_args_list
    )
    insertar.assert_called_once_with(conn, 42, cambio, 7, HOY, permitir_archivos=True)


def test_relevo_rechaza_version_desactualizada_sin_escribir(regla):
    conn = Mock()
    conn.execute.return_value.scalar_one_or_none.return_value = 1
    conn.execute.return_value.first.return_value = Mock(IdVersion=6, FechaInicio=INICIO)
    cambio = representacion_empresarial.CambioRepresentacion(
        **regla.model_dump(), id_version_anterior=5
    )
    with pytest.raises(HTTPException) as error:
        representacion_empresarial.cambiar_version(conn, 42, "001", cambio, 7, HOY)
    assert error.value.status_code == 409
    assert conn.execute.call_count == 2


@pytest.mark.parametrize(
    ("minimo", "acreditacion", "codigo"),
    [
        (1, {"idVersion": 5, "idFirmante": 7, "referencia": "QA-APERTURA"}, None),
        (1, None, "ACREDITACION_APERTURA_REQUERIDA"),
        (
            1,
            {"idVersion": 4, "idFirmante": 7, "referencia": "QA-APERTURA"},
            "REPRESENTACION_CAMBIO",
        ),
        (
            2,
            {"idVersion": 5, "idFirmante": 7, "referencia": "QA-APERTURA"},
            "APERTURA_FIRMA_CONJUNTA_NO_VERIFICABLE",
        ),
    ],
)
def test_apertura_empresarial_vincula_evidencia_o_rechaza_antes_de_escribir(
    monkeypatch, minimo, acreditacion, codigo
):
    conn = Mock()
    conn.execute.return_value.one_or_none.return_value = Mock(
        IdVersion=5, MinimoFirmantes=minimo
    )
    monkeypatch.setattr(cuentas, "hoy", lambda: HOY)
    monkeypatch.setattr(
        cuentas.clientes_repository,
        "bloquear_cliente",
        lambda *_: {
            "tipo_cliente": "Juridico",
            "fecha_nacimiento": None,
        },
    )
    monkeypatch.setattr(cuentas, "cliente_habilitado", lambda *_: Mock(habilitado=True))
    exigir = Mock()
    monkeypatch.setattr(cuentas.requisitos_producto, "exigir", exigir)
    monkeypatch.setattr(
        cuentas.repository,
        "obtener_subproducto",
        lambda *_: {"tipo_producto": "Cuenta"},
    )
    monkeypatch.setattr(
        cuentas.productos_service, "cliente_elegible", lambda *_: (True, [])
    )
    monkeypatch.setattr(
        cuentas.productos_service,
        "condiciones_vigentes",
        lambda *_: {"monto_apertura_minimo": 0},
    )
    monkeypatch.setattr(
        cuentas.repository, "obtener_agencia", lambda *_: {"estado": "A"}
    )
    numero = Mock(return_value="QA-CTA")
    crear = Mock(return_value=24)
    validar = Mock()
    monkeypatch.setattr(cuentas, "siguiente_numero_cuenta", numero)
    monkeypatch.setattr(cuentas.repository, "registrar_apertura", crear)
    monkeypatch.setattr(cuentas, "obtener_cuenta", lambda *_: Mock(id_cuenta=24))
    monkeypatch.setattr(cuentas, "validar_firmante_apertura", validar)
    legado = Mock()
    monkeypatch.setattr(cuentas, "relacion_vigente", legado)
    solicitud = CuentaPendienteCreate.model_validate(
        {
            "idCliente": 42,
            "idSubProducto": 1,
            "acreditacion": acreditacion,
        }
    )
    if codigo:
        with pytest.raises(HTTPException) as error:
            cuentas.abrir_cuenta_pendiente(conn, solicitud, "001", 20)
        assert codigo_error(error.value.detail) == codigo
        numero.assert_not_called()
        crear.assert_not_called()
        assert conn.execute.call_count == 1
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()
    else:
        assert (
            cuentas.abrir_cuenta_pendiente(conn, solicitud, "001", 20).id_cuenta == 24
        )
        validar.assert_called_once_with(conn, 5, 7, HOY)
        crear.assert_called_once()
        exigir.assert_called_once_with(conn, 42, 1, HOY)
        sql, parametros = conn.execute.call_args.args
        assert "INSERT Cuentas.CuentaAutorizado" in str(sql)
        assert parametros == {
            "cuenta": 24,
            "cliente": 7,
            "inicio": HOY,
            "actor": 20,
            "version": 5,
            "respaldo": "QA-APERTURA",
        }
        conn.commit.assert_called_once()
    legado.assert_not_called()


def test_alta_de_autorizado_no_reutiliza_representante_anterior(monkeypatch):
    conn = Mock()
    conn.begin.return_value = nullcontext()
    conn.execute.return_value.scalar_one_or_none.return_value = date(1980, 1, 1)
    monkeypatch.setattr(autorizados, "_titular", lambda *_: 42)
    monkeypatch.setattr(autorizados, "hoy", lambda: HOY)
    monkeypatch.setattr(autorizados, "edad_mayoria", lambda *_: 18)
    monkeypatch.setattr(autorizados, "regla_empresarial_vigente", lambda *_: (5, 1))
    anterior = Mock()
    monkeypatch.setattr(autorizados, "relacion_vigente", anterior)
    datos = AutorizadoCuentaCreate.model_validate(
        {"idClienteAutorizado": 7, "rol": "RepresentanteLegal"}
    )

    with pytest.raises(HTTPException) as error:
        autorizados.agregar(conn, 24, "001", datos, 20)

    assert codigo_error(error.value.detail) == "ACREDITACION_AUTORIZADO_REQUERIDA"
    anterior.assert_not_called()
    assert conn.execute.call_count == 1


def codigo_error(detalle: object) -> object:
    assert isinstance(detalle, dict)
    return detalle["code"]
