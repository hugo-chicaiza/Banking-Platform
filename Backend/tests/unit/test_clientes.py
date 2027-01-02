from dataclasses import replace

"""Pruebas unitarias de:

- CLI-01 · POST /api/v1/clientes/validaciones/documento
- CLI-02 · POST /api/v1/clientes
- CLI-03 / CLI-04 / CLI-08 · Listado, detalle y perfil del cliente
- CLI-09 · GET /api/v1/clientes/{idCliente}/direcciones
- CLI-10 · POST /api/v1/clientes/{idCliente}/direcciones
- CLI-11 · PATCH /api/v1/clientes/{idCliente}/direcciones/{idDireccion}
- CLI-12 · DELETE /api/v1/clientes/{idCliente}/direcciones/{idDireccion}
- CLI-13 / CLI-14 · Registro e historial de evaluaciones de riesgo

No requieren base de datos: se monkeypatcha el repositorio.
"""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

AVISO_DATOS = MagicMock()


@pytest.fixture(autouse=True)
def _catalogo_direcciones_aislado(monkeypatch):
    """Estos casos usan repositorios falsos; el catálogo SQL se prueba por separado."""
    from app.modules.clientes import service

    monkeypatch.setattr(service, "validar_tipo_direccion", lambda conn, codigo: None)
    monkeypatch.setattr(service, "activar_si_cumple", lambda *args, **kwargs: False)
    # El aviso del cambio se prueba en test_eventos_avisos.py
    AVISO_DATOS.reset_mock()
    monkeypatch.setattr(service.eventos, "datos_cambiados", AVISO_DATOS)


from fastapi import Response
from pydantic import ValidationError
from sqlalchemy import Connection

from app.core.security import auth
from app.core.security.auth import Usuario, require_roles
from app.core.security.permisos import permisos_de
from app.main import app
from app.modules.aprobaciones.contratos import SolicitudAceptada
from app.modules.clientes import repository, router, service
from app.modules.clientes.schemas import (
    ClienteBusqueda,
    ClienteCreate,
    ClienteEstadoUpdate,
    ClienteUpdate,
    DireccionCreate,
    PageClienteHistorial,
    RiesgoCreate,
    RiesgoRegistrado,
)

# Cédulas y RUCs válidos conocidos
CEDULA_VALIDA_1 = "1710034065"
CEDULA_VALIDA_2 = "0926687856"
CEDULA_VALIDA_EXTERIOR = "3000000012"
RUC_VALIDO = "1710034065001"
PASAPORTE_VALIDO = "A12345678"


class _FakeConn:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


def _fake_conn() -> Connection:
    """Retorna un _FakeConn casteado a Connection para pyright."""
    return cast(Connection, _FakeConn())


def _assert_http_error(
    exc_info: pytest.ExceptionInfo[service.HTTPException], status: int, code: str
) -> None:
    """Verifica status y code asegurando tipo dict para Pyright."""
    assert exc_info.value.status_code == status
    detail = exc_info.value.detail
    assert isinstance(detail, dict)
    assert detail.get("code") == code


# ---------------------------------------------------------------------------
# Pruebas de Algoritmo Módulo 10 (Lógica Pura en Service)
# ---------------------------------------------------------------------------


def test_modulo10_cedula_valida():
    valida, motivo = service.validar_cedula_ecuatoriana(CEDULA_VALIDA_1)
    assert valida is True
    assert "válida" in motivo.lower()

    valida, _ = service.validar_cedula_ecuatoriana(CEDULA_VALIDA_2)
    assert valida is True

    valida, _ = service.validar_cedula_ecuatoriana(CEDULA_VALIDA_EXTERIOR)
    assert valida is True


def test_modulo10_cedula_longitud_incorrecta():
    valida, motivo = service.validar_cedula_ecuatoriana("171003406")
    assert valida is False
    assert "10 dígitos" in motivo

    valida, motivo = service.validar_cedula_ecuatoriana("17100340655")
    assert valida is False
    assert "10 dígitos" in motivo


def test_modulo10_cedula_no_numerica():
    valida, motivo = service.validar_cedula_ecuatoriana("171003406A")
    assert valida is False
    assert "10 dígitos numéricos" in motivo


def test_modulo10_cedula_provincia_invalida():
    valida, motivo = service.validar_cedula_ecuatoriana("0010034065")
    assert valida is False
    assert "provincia" in motivo.lower()

    valida, motivo = service.validar_cedula_ecuatoriana("2510034065")
    assert valida is False
    assert "provincia" in motivo.lower()


def test_modulo10_cedula_tercer_digito_invalido():
    valida, motivo = service.validar_cedula_ecuatoriana("1760034065")
    assert valida is False
    assert "tercer dígito" in motivo.lower()


def test_modulo10_cedula_digito_verificador_incorrecto():
    valida, motivo = service.validar_cedula_ecuatoriana("1710034064")
    assert valida is False
    assert "dígito verificador" in motivo.lower()


# ---------------------------------------------------------------------------
# Pruebas de RUC
# ---------------------------------------------------------------------------


def test_validar_ruc_valido():
    valida, motivo = service.validar_ruc(RUC_VALIDO)
    assert valida is True
    assert "válido" in motivo.lower()


def test_validar_ruc_no_termina_en_001():
    valida, motivo = service.validar_ruc("1710034065002")
    assert valida is False
    assert "001" in motivo


def test_validar_ruc_longitud_incorrecta():
    valida, motivo = service.validar_ruc("171003406500")
    assert valida is False
    assert "13 dígitos" in motivo


def test_validar_ruc_base_cedula_invalida():
    valida, motivo = service.validar_ruc("1710034064001")
    assert valida is False
    assert "Base de cédula" in motivo


# ---------------------------------------------------------------------------
# Pruebas de Pasaporte
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("pasaporte", ["ABC12", "A12345678", "PASS123456789"])
def test_validar_pasaporte_valido(pasaporte):
    valida, motivo = service.validar_pasaporte(pasaporte)
    assert valida is True
    assert "válido" in motivo.lower()


@pytest.mark.parametrize(
    "pasaporte",
    [
        "A12",
        "PASS1234567890123",
        "PASS-1234",
        "PASS 1234",
    ],
)
def test_validar_pasaporte_invalido(pasaporte):
    valida, motivo = service.validar_pasaporte(pasaporte)
    assert valida is False
    assert "alfanuméricos" in motivo


# ---------------------------------------------------------------------------
# Pruebas de Servicio CLI-01 (Validación + BD Mockeada)
# ---------------------------------------------------------------------------


def test_service_documento_valido_y_disponible(monkeypatch):
    conn = MagicMock()
    monkeypatch.setattr(
        repository, "obtener_cliente_por_identificacion", lambda c, doc: None
    )

    resultado = service.validar_identificacion(conn, "C", CEDULA_VALIDA_1)

    assert resultado.valida is True
    assert resultado.existe is False
    assert resultado.id_cliente is None
    assert "disponible" in resultado.mensaje.lower()


def test_service_documento_valido_pero_ya_registrado(monkeypatch):
    conn = MagicMock()
    monkeypatch.setattr(
        repository,
        "obtener_cliente_por_identificacion",
        lambda c, doc: {"id_cliente": 77, "estado": "Activo"},
    )

    resultado = service.validar_identificacion(conn, "C", CEDULA_VALIDA_1)

    assert resultado.valida is True
    assert resultado.existe is True
    assert resultado.id_cliente == 77
    assert "registrada" in resultado.mensaje.lower()


def test_service_documento_invalido_no_consulta_db(monkeypatch):
    conn = MagicMock()
    resultado = service.validar_identificacion(conn, "C", "1710034064")

    assert resultado.valida is False
    assert resultado.existe is False
    assert resultado.id_cliente is None
    assert "dígito verificador" in resultado.mensaje.lower()


# ---------------------------------------------------------------------------
# Pruebas de Servicio CLI-02 (Registro de Clientes)
# ---------------------------------------------------------------------------


def _payload_natural_valido() -> ClienteCreate:
    return ClienteCreate(
        identificacion=CEDULA_VALIDA_1,
        tipo_documento="C",
        tipo_cliente="Natural",
        nombres="María José",
        apellidos="López Pérez",
        id_actividad_economica=1,
        fecha_nacimiento=date(1990, 5, 14),
        genero="F",
        estado_civil="Soltero",
        codigo_pais_nacionalidad="ECU",
        telefono_convencional="022345678",
        telefono_celular="0991234567",
        email="maria.lopez@correo.ec",
        consentimiento_datos=True,
        direccion=DireccionCreate(
            tipo_direccion="Domicilio",
            codigo_pais="ECU",
            id_ciudad=1,
            sector="La Mariscal",
            calle_direccion="Av. Amazonas N24-123",
            referencia_ubicacion="Frente al parque",
            codigo_postal="170143",
            es_principal=True,
        ),
    )


def _patch_repo_catalogos_ok(monkeypatch):
    monkeypatch.setattr(repository, "existe_pais", lambda conn, codigo: True)
    monkeypatch.setattr(repository, "existe_ciudad", lambda conn, id_c, codigo: True)
    monkeypatch.setattr(
        repository, "existe_actividad_economica", lambda conn, id_act: True
    )


def _mock_documentos_alta(monkeypatch, dominios=()):
    from app.modules.clientes import documentos_identidad, ficha_unica

    def validar(conn, consulta):
        anterior = documentos_identidad.ANTERIORES[consulta.tipo_documento]
        ok, motivo = service.validar_formato_documento(anterior, consulta.numero)
        if not ok:
            raise service.problema(422, "DOCUMENTO_INVALIDO", motivo)
        return {
            "Activo": True,
            "PermitePrincipal": True,
            "AplicaNatural": True,
            "AplicaJuridico": True,
            "RequiereVencimiento": False,
        }

    monkeypatch.setattr(documentos_identidad, "validar", validar)
    monkeypatch.setattr(documentos_identidad, "bloquear_identidad", lambda *_: None)
    monkeypatch.setattr(
        documentos_identidad,
        "buscar",
        lambda *_, **__: service.ValidacionIdentificacion(
            valida=True, existe=False, mensaje="Disponible"
        ),
    )
    monkeypatch.setattr(documentos_identidad, "insertar", lambda *_, **__: 1)
    enlazar = MagicMock()
    monkeypatch.setattr(ficha_unica, "enlazar_garantes", enlazar)
    monkeypatch.setattr(
        service.correo_principal.general, "valor", lambda *_: list(dominios)
    )
    return enlazar


def test_alta_normaliza_correo_y_rechaza_dominio_bloqueado_sin_escribir(monkeypatch):
    conn = MagicMock(spec=Connection)
    _mock_documentos_alta(monkeypatch, dominios=("Bloqueado.Example",))
    _patch_repo_catalogos_ok(monkeypatch)
    monkeypatch.setattr(service, "edad_mayoria", lambda *_: 18)
    crear = MagicMock()
    monkeypatch.setattr(repository, "crear_cliente", crear)
    datos = _payload_natural_valido().model_dump()
    datos["email"] = "  Persona@BLOQUEADO.EXAMPLE  "
    payload = ClienteCreate.model_validate(datos)

    assert payload.email == "persona@bloqueado.example"
    with pytest.raises(HTTPException) as error:
        service.registrar_cliente(conn, payload, 7, "127.0.0.1")
    _assert_http_error(error, 422, "DOMINIO_BLOQUEADO")
    crear.assert_not_called()
    conn.commit.assert_not_called()


def test_registrar_cliente_natural_exitoso(monkeypatch):
    conn = _fake_conn()
    monkeypatch.setattr(service, "edad_mayoria", lambda *_: 18)
    enlazar = _mock_documentos_alta(monkeypatch)
    payload = _payload_natural_valido()

    _patch_repo_catalogos_ok(monkeypatch)
    monkeypatch.setattr(
        repository, "obtener_cliente_por_identificacion", lambda conn, doc: None
    )

    ahora = datetime.now(UTC)
    mock_db_res = {
        "id_cliente": 101,
        "identificacion": payload.identificacion,
        "tipo_documento": payload.tipo_documento,
        "tipo_cliente": payload.tipo_cliente,
        "nombres": payload.nombres,
        "apellidos": payload.apellidos,
        "razon_social": None,
        "nombre_comercial": None,
        "id_actividad_economica": payload.id_actividad_economica,
        "fecha_nacimiento": payload.fecha_nacimiento,
        "genero": payload.genero,
        "estado_civil": payload.estado_civil,
        "codigo_pais_nacionalidad": payload.codigo_pais_nacionalidad,
        "telefono_convencional": payload.telefono_convencional,
        "telefono_celular": payload.telefono_celular,
        "email": payload.email,
        "consentimiento_datos": True,
        "fecha_consentimiento": ahora,
        "estado": "Pendiente",
        "fecha_registro": ahora,
        "creado_por": 1,
        "direcciones": [
            {
                "id_direccion": 55,
                "tipo_direccion": payload.direccion.tipo_direccion,
                "codigo_pais": payload.direccion.codigo_pais,
                "id_ciudad": payload.direccion.id_ciudad,
                "sector": payload.direccion.sector,
                "calle_direccion": payload.direccion.calle_direccion,
                "referencia_ubicacion": payload.direccion.referencia_ubicacion,
                "codigo_postal": payload.direccion.codigo_postal,
                "es_principal": True,
                "estado": "Activo",
            }
        ],
    }
    monkeypatch.setattr(
        repository, "crear_cliente", lambda *args, **kwargs: mock_db_res
    )

    cliente = service.registrar_cliente(conn, payload, 1, "127.0.0.1")

    assert cliente.id_cliente == 101
    assert cliente.estado == "Pendiente"
    assert cliente.nombres == "María José"
    assert len(cliente.direcciones) == 1
    assert cliente.direcciones[0].id_direccion == 55
    # Si ya constaba como garante externo, su registro queda en esta ficha (CLI-I02.2)
    enlazar.assert_called_once_with(conn, 101, actor=1, ip="127.0.0.1")


def test_registrar_cliente_juridico_exitoso(monkeypatch):
    conn = _fake_conn()
    _mock_documentos_alta(monkeypatch)
    payload = _payload_natural_valido()
    payload.tipo_cliente = "Juridico"
    payload.identificacion = RUC_VALIDO
    payload.tipo_documento = "R"
    payload.razon_social = "Empresa Ejemplo S.A."
    payload.apellidos = None
    payload.genero = None
    payload.estado_civil = None

    _patch_repo_catalogos_ok(monkeypatch)
    monkeypatch.setattr(
        repository, "obtener_cliente_por_identificacion", lambda conn, doc: None
    )

    ahora = datetime.now(UTC)
    mock_db_res = {
        "id_cliente": 202,
        "identificacion": payload.identificacion,
        "tipo_documento": payload.tipo_documento,
        "tipo_cliente": payload.tipo_cliente,
        "nombres": payload.nombres,
        "apellidos": None,
        "razon_social": payload.razon_social,
        "nombre_comercial": "Ejemplo Comercial",
        "id_actividad_economica": payload.id_actividad_economica,
        "fecha_nacimiento": payload.fecha_nacimiento,
        "genero": None,
        "estado_civil": None,
        "codigo_pais_nacionalidad": payload.codigo_pais_nacionalidad,
        "telefono_convencional": payload.telefono_convencional,
        "telefono_celular": payload.telefono_celular,
        "email": payload.email,
        "consentimiento_datos": True,
        "fecha_consentimiento": ahora,
        "estado": "Pendiente",
        "fecha_registro": ahora,
        "creado_por": 1,
        "direcciones": [],
    }
    monkeypatch.setattr(
        repository, "crear_cliente", lambda *args, **kwargs: mock_db_res
    )

    cliente = service.registrar_cliente(conn, payload, 1, "127.0.0.1")

    assert cliente.id_cliente == 202
    assert cliente.razon_social == "Empresa Ejemplo S.A."
    assert cliente.apellidos is None


@pytest.mark.parametrize("caso", ["guardado", "falla_auditoria", "sin_representante"])
def test_alta_empresarial_confirma_junto_con_representacion_y_auditoria(
    monkeypatch, caso
):
    from app.modules.clientes import tutores

    fecha = date(2026, 12, 2)
    monkeypatch.setattr(service, "hoy", lambda: fecha)
    _mock_documentos_alta(monkeypatch)
    _patch_repo_catalogos_ok(monkeypatch)
    base = _payload_natural_valido().model_dump()
    base.update(
        tipo_cliente="Juridico",
        identificacion=RUC_VALIDO,
        tipo_documento="R",
        nombres=None,
        apellidos=None,
        genero=None,
        estado_civil=None,
        fecha_nacimiento=None,
        razon_social="Empresa ficticia S.A.",
    )
    payload = tutores.ClienteAltaEmpresarial.model_validate(
        {
            **base,
            "fecha_constitucion": date(2020, 1, 1),
            "representacion": {
                "fechaEfectiva": fecha,
                "representantes": [],
                "minimoFirmantes": 1,
            },
            "consentimiento_empresarial": {"versionTexto": "QA-v1", "firmas": []},
        }
    )
    conn = MagicMock()
    operaciones = MagicMock()
    registro = operaciones.registro
    registro.confirmar.side_effect = (
        RuntimeError("Encolado de prueba") if caso == "falla_auditoria" else None
    )
    operaciones.crear.return_value = {"id_cliente": 44}
    operaciones.guardar.return_value = 8
    operaciones.attach_mock(conn, "conn")
    monkeypatch.setattr(repository, "crear_cliente", operaciones.crear)
    monkeypatch.setattr(service, "guardar_representacion_inicial", operaciones.guardar)
    monkeypatch.setattr(service, "Cliente", lambda **datos: datos)

    if caso == "sin_representante":
        payload.representacion = None
        with pytest.raises(HTTPException) as error:
            service.registrar_cliente(conn, payload, 7, "127.0.0.1", registro=registro)
        assert error.value.status_code == 422
        assert error.value.detail == {
            "code": "JURIDICO_SIN_REPRESENTANTE",
            "message": "Acredita un representante.",
        }
        operaciones.crear.assert_not_called()
        operaciones.guardar.assert_not_called()
        registro.confirmar.assert_not_called()
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()
        return
    if caso == "falla_auditoria":
        with pytest.raises(RuntimeError, match="Encolado de prueba"):
            service.registrar_cliente(conn, payload, 7, "127.0.0.1", registro=registro)
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()
    else:
        service.registrar_cliente(conn, payload, 7, "127.0.0.1", registro=registro)
        conn.rollback.assert_not_called()
        conn.commit.assert_called_once()
    orden = [llamada[0] for llamada in operaciones.mock_calls]
    assert (
        orden.index("crear")
        < orden.index("guardar")
        < orden.index("registro.confirmar")
    )
    if caso == "guardado":
        assert orden.index("registro.confirmar") < orden.index("conn.commit")


@pytest.mark.parametrize("caso", ["sin_tutor", "tutor_falla", "tutor_guardado"])
def test_alta_menor_con_tutor_es_atomica(monkeypatch, caso):
    from app.modules.clientes import tutores

    fecha = date(2026, 11, 27)
    monkeypatch.setattr(service, "hoy", lambda: fecha)
    monkeypatch.setattr(service, "edad_mayoria", lambda *_: 18)
    _mock_documentos_alta(monkeypatch)
    _patch_repo_catalogos_ok(monkeypatch)
    base = _payload_natural_valido().model_dump()
    base["fecha_nacimiento"] = date(2015, 1, 1)
    tutor = tutores.AltaTutor(
        id_cliente_relacionado=2,
        fecha_efectiva=fecha,
        tipo_respaldo="Acta",
        referencia_respaldo="QA-39",
    )
    payload = tutores.ClienteAlta(
        **base,
        tutor=None if caso == "sin_tutor" else tutor,
        riesgo=RiesgoCreate(esPEP=False),
    )
    crear = MagicMock(return_value={"id_cliente": 44})
    vincular = MagicMock(return_value=6)
    auditoria = MagicMock()
    conn = MagicMock()
    monkeypatch.setattr(repository, "crear_cliente", crear)
    monkeypatch.setattr(tutores, "registrar_tutor_inicial", vincular)
    monkeypatch.setattr(tutores, "auditar_tutor", auditoria)
    monkeypatch.setattr(service, "Cliente", lambda **datos: datos)

    if caso == "sin_tutor":
        with pytest.raises(HTTPException) as error:
            service.registrar_cliente(conn, payload, 7, "127.0.0.1")
        assert error.value.status_code == 422
        crear.assert_not_called()
        conn.commit.assert_not_called()
    elif caso == "tutor_falla":
        vincular.side_effect = RuntimeError("Fallo al insertar el vínculo")
        with pytest.raises(RuntimeError, match="Fallo al insertar"):
            service.registrar_cliente(conn, payload, 7, "127.0.0.1")
        crear.assert_called_once()
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()
        auditoria.assert_not_called()
    else:
        assert service.registrar_cliente(conn, payload, 7, "127.0.0.1") == {
            "id_cliente": 44
        }
        vincular.assert_called_once_with(conn, 44, tutor, 7, fecha)
        conn.commit.assert_called_once()
        auditoria.assert_called_once_with("CLI_RELACION_INICIADA", 6, 7, "127.0.0.1")


def test_registrar_cliente_validaciones_negocio_422(monkeypatch):
    conn = _fake_conn()
    _mock_documentos_alta(monkeypatch)
    _patch_repo_catalogos_ok(monkeypatch)
    monkeypatch.setattr(
        repository, "obtener_cliente_por_identificacion", lambda c, doc: None
    )

    # 1. Sin consentimiento
    p_consent = _payload_natural_valido()
    p_consent.consentimiento_datos = False
    with pytest.raises(service.HTTPException) as exc1:
        service.registrar_cliente(conn, p_consent, 1, "127.0.0.1")
    _assert_http_error(exc1, 422, "CONSENTIMIENTO_REQUERIDO")

    # 2. Fecha nacimiento futura
    p_fecha = _payload_natural_valido()
    p_fecha.fecha_nacimiento = date.today() + timedelta(days=1)
    with pytest.raises(service.HTTPException) as exc2:
        service.registrar_cliente(conn, p_fecha, 1, "127.0.0.1")
    _assert_http_error(exc2, 422, "FECHA_NACIMIENTO_INVALIDA")

    # 3. Documento con formato inválido
    p_doc = _payload_natural_valido()
    p_doc.identificacion = "1710034064"
    with pytest.raises(service.HTTPException) as exc3:
        service.registrar_cliente(conn, p_doc, 1, "127.0.0.1")
    _assert_http_error(exc3, 422, "DOCUMENTO_INVALIDO")

    # 4. Tipo persona Natural con razonSocial prohibida
    p_nat = _payload_natural_valido()
    p_nat.razon_social = "No permitida"
    with pytest.raises(service.HTTPException) as exc4:
        service.registrar_cliente(conn, p_nat, 1, "127.0.0.1")
    _assert_http_error(exc4, 422, "TIPO_PERSONA_INVALIDO")

    # 5. Tipo persona Juridico con apellidos prohibidos
    p_jur = _payload_natural_valido()
    p_jur.tipo_cliente = "Juridico"
    p_jur.identificacion = RUC_VALIDO
    p_jur.tipo_documento = "R"
    p_jur.razon_social = "Empresa S.A."
    p_jur.apellidos = "No permitidos"
    with pytest.raises(service.HTTPException) as exc5:
        service.registrar_cliente(conn, p_jur, 1, "127.0.0.1")
    _assert_http_error(exc5, 422, "TIPO_PERSONA_INVALIDO")


def test_registrar_cliente_duplicado_409(monkeypatch):
    conn = _fake_conn()
    _mock_documentos_alta(monkeypatch)
    from app.modules.clientes import documentos_identidad

    monkeypatch.setattr(
        documentos_identidad,
        "buscar",
        lambda *_, **__: service.ValidacionIdentificacion(
            valida=True, existe=True, id_cliente=99, mensaje="Encontrado"
        ),
    )

    with pytest.raises(service.HTTPException) as exc:
        service.registrar_cliente(conn, _payload_natural_valido(), 1, "127.0.0.1")

    _assert_http_error(exc, 409, "DOCUMENTO_DUPLICADO")


def test_registrar_cliente_catalogos_invalidos_422(monkeypatch):
    conn = _fake_conn()
    _mock_documentos_alta(monkeypatch)
    _patch_repo_catalogos_ok(monkeypatch)
    monkeypatch.setattr(
        repository, "obtener_cliente_por_identificacion", lambda c, doc: None
    )

    # 1. Pais no existe
    monkeypatch.setattr(repository, "existe_pais", lambda c, cod: False)
    with pytest.raises(service.HTTPException) as exc1:
        service.registrar_cliente(conn, _payload_natural_valido(), 1, "127.0.0.1")
    _assert_http_error(exc1, 422, "CATALOGO_INVALIDO")

    # 2. Ciudad no existe
    monkeypatch.setattr(repository, "existe_pais", lambda c, cod: True)
    monkeypatch.setattr(repository, "existe_ciudad", lambda c, cid, cod: False)
    with pytest.raises(service.HTTPException) as exc2:
        service.registrar_cliente(conn, _payload_natural_valido(), 1, "127.0.0.1")
    _assert_http_error(exc2, 422, "CATALOGO_INVALIDO")


# ===========================================================================
# CLI-09..CLI-12 · Direcciones del cliente
# ===========================================================================


def _direccion_row(**overrides: Any) -> dict[str, Any]:
    """Fábrica de fila de dirección para evitar duplicación (SonarQube)."""
    base: dict[str, Any] = {
        "id_direccion": 1,
        "tipo_direccion": "Domicilio",
        "codigo_pais": "ECU",
        "id_ciudad": 1,
        "sector": "La Mariscal",
        "calle_direccion": "Av. Amazonas N24-123",
        "referencia_ubicacion": "Frente al parque",
        "codigo_postal": "170143",
        "es_principal": True,
        "estado": "Activo",
    }
    base.update(overrides)
    return base


def _patch_cliente_existe(
    monkeypatch, *, estado: str = "Activo", id_cliente: int = 10
) -> None:
    """Mismo cliente para lecturas normales y bloqueadas de las escrituras."""
    for metodo in ("obtener_cliente_por_id", "bloquear_cliente"):
        monkeypatch.setattr(
            repository,
            metodo,
            lambda conn, cid: {"id_cliente": id_cliente, "estado": estado},
        )


def _patch_cliente_no_existe(monkeypatch) -> None:
    """Mockea obtener_cliente_por_id para que retorne None."""
    monkeypatch.setattr(repository, "obtener_cliente_por_id", lambda conn, cid: None)
    monkeypatch.setattr(repository, "bloquear_cliente", lambda conn, cid: None)


# ---------------------------------------------------------------------------
# CLI-09 · Listar direcciones
# ---------------------------------------------------------------------------


def test_cli09_listar_direcciones_caso_feliz(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)

    filas = [
        _direccion_row(id_direccion=1, es_principal=True),
        _direccion_row(id_direccion=2, es_principal=False, estado="Inactivo"),
    ]
    monkeypatch.setattr(repository, "listar_direcciones", lambda conn, cid: filas)

    resultado = service.listar_direcciones(conn, 10)

    assert len(resultado) == 2
    assert resultado[0].id_direccion == 1
    assert resultado[0].es_principal is True
    assert resultado[1].estado == "Inactivo"


def test_cli09_listar_direcciones_cliente_no_existe(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_no_existe(monkeypatch)

    with pytest.raises(service.HTTPException) as exc:
        service.listar_direcciones(conn, 999)

    _assert_http_error(exc, 404, "CLIENTE_NO_ENCONTRADO")


def test_cli09_listar_direcciones_vacia(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)
    monkeypatch.setattr(repository, "listar_direcciones", lambda conn, cid: [])

    resultado = service.listar_direcciones(conn, 10)
    assert resultado == []


# ---------------------------------------------------------------------------
# CLI-10 · Agregar dirección
# ---------------------------------------------------------------------------


def _payload_direccion_nueva(**overrides: Any) -> service.DireccionNueva:
    """Fábrica de payload DireccionNueva para evitar duplicación."""
    defaults: dict[str, Any] = {
        "tipo_direccion": "Domicilio",
        "codigo_pais": "ECU",
        "id_ciudad": 1,
        "sector": "La Mariscal",
        "calle_direccion": "Av. Amazonas N24-123",
        "referencia_ubicacion": "Frente al parque",
        "codigo_postal": "170143",
        "es_principal": False,
    }
    defaults.update(overrides)
    return service.DireccionNueva(**defaults)


def _patch_insertar_direccion(monkeypatch, **overrides: Any) -> None:
    """Mockea insertar_direccion para retornar una dirección con overrides."""

    def _insertar(conn, cid, datos, *, modificado_por, direccion_ip):
        return _direccion_row(
            id_direccion=10,
            es_principal=datos.get("es_principal", False),
            **overrides,
        )

    monkeypatch.setattr(repository, "insertar_direccion", _insertar)


def test_cli10_agregar_direccion_caso_feliz(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)
    monkeypatch.setattr(repository, "existe_ciudad", lambda c, cid, cod: True)
    _patch_insertar_direccion(monkeypatch)

    resultado = service.agregar_direccion(
        conn, 10, _payload_direccion_nueva(), 1, "127.0.0.1"
    )

    assert resultado.id_direccion == 10
    assert resultado.estado == "Activo"
    AVISO_DATOS.assert_called_once_with(conn, 10, ("direccion",))


def test_cli10_agregar_direccion_como_principal(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)
    monkeypatch.setattr(repository, "existe_ciudad", lambda c, cid, cod: True)
    _patch_insertar_direccion(monkeypatch)

    resultado = service.agregar_direccion(
        conn, 10, _payload_direccion_nueva(es_principal=True), 1, "127.0.0.1"
    )

    assert resultado.es_principal is True


def test_cli10_agregar_direccion_cliente_no_existe(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_no_existe(monkeypatch)

    with pytest.raises(service.HTTPException) as exc:
        service.agregar_direccion(conn, 999, _payload_direccion_nueva(), 1, "127.0.0.1")

    _assert_http_error(exc, 404, "CLIENTE_NO_ENCONTRADO")


def test_cli10_agregar_direccion_cliente_eliminado(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch, estado="Eliminado")

    with pytest.raises(service.HTTPException) as exc:
        service.agregar_direccion(conn, 10, _payload_direccion_nueva(), 1, "127.0.0.1")

    _assert_http_error(exc, 409, "CLIENTE_ELIMINADO")


def test_cli10_agregar_direccion_ciudad_invalida(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)
    monkeypatch.setattr(repository, "existe_ciudad", lambda c, cid, cod: False)

    with pytest.raises(service.HTTPException) as exc:
        service.agregar_direccion(conn, 10, _payload_direccion_nueva(), 1, "127.0.0.1")

    _assert_http_error(exc, 422, "CATALOGO_INVALIDO")


# ---------------------------------------------------------------------------
# CLI-11 · Editar dirección
# ---------------------------------------------------------------------------


def _payload_direccion_update(**overrides: Any) -> service.DireccionUpdate:
    """Fábrica de payload DireccionUpdate para evitar duplicación."""
    return service.DireccionUpdate(**overrides)


def test_cli11_editar_direccion_caso_feliz(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)

    dir_actual = _direccion_row(id_direccion=5, sector="Centro")
    monkeypatch.setattr(repository, "obtener_direccion", lambda c, cid, did: dir_actual)

    dir_actualizada = _direccion_row(id_direccion=5, sector="Norte")
    monkeypatch.setattr(
        repository,
        "actualizar_direccion",
        lambda c, cid, did, cambios, **kw: dir_actualizada,
    )

    resultado = service.editar_direccion(
        conn, 10, 5, _payload_direccion_update(sector="Norte"), 1, "127.0.0.1"
    )

    assert resultado.id_direccion == 5
    assert resultado.sector == "Norte"
    AVISO_DATOS.assert_called_once_with(conn, 10, ("direccion",))


def test_cli11_editar_direccion_promover_principal(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)

    dir_actual = _direccion_row(id_direccion=5, es_principal=False)
    monkeypatch.setattr(repository, "obtener_direccion", lambda c, cid, did: dir_actual)

    dir_actualizada = _direccion_row(id_direccion=5, es_principal=True)
    monkeypatch.setattr(
        repository,
        "actualizar_direccion",
        lambda c, cid, did, cambios, **kw: dir_actualizada,
    )

    resultado = service.editar_direccion(
        conn, 10, 5, _payload_direccion_update(es_principal=True), 1, "127.0.0.1"
    )

    assert resultado.es_principal is True


def test_cli11_editar_direccion_sin_cambios(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)

    dir_actual = _direccion_row(id_direccion=5, sector="La Mariscal")
    monkeypatch.setattr(repository, "obtener_direccion", lambda c, cid, did: dir_actual)

    # Enviar el mismo sector → no debería llamar a actualizar_direccion
    resultado = service.editar_direccion(
        conn, 10, 5, _payload_direccion_update(sector="La Mariscal"), 1, "127.0.0.1"
    )

    assert resultado.id_direccion == 5
    assert resultado.sector == "La Mariscal"


def test_cli11_editar_direccion_cliente_no_existe(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_no_existe(monkeypatch)

    with pytest.raises(service.HTTPException) as exc:
        service.editar_direccion(
            conn, 999, 5, _payload_direccion_update(sector="X"), 1, "127.0.0.1"
        )

    _assert_http_error(exc, 404, "CLIENTE_NO_ENCONTRADO")


def test_cli11_editar_direccion_no_encontrada(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)
    monkeypatch.setattr(repository, "obtener_direccion", lambda c, cid, did: None)

    with pytest.raises(service.HTTPException) as exc:
        service.editar_direccion(
            conn, 10, 999, _payload_direccion_update(sector="X"), 1, "127.0.0.1"
        )

    _assert_http_error(exc, 404, "DIRECCION_NO_ENCONTRADA")


def test_cli11_editar_direccion_ciudad_invalida(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)

    dir_actual = _direccion_row(id_direccion=5)
    monkeypatch.setattr(repository, "obtener_direccion", lambda c, cid, did: dir_actual)
    monkeypatch.setattr(repository, "existe_ciudad", lambda c, cid, cod: False)

    with pytest.raises(service.HTTPException) as exc:
        service.editar_direccion(
            conn, 10, 5, _payload_direccion_update(id_ciudad=999), 1, "127.0.0.1"
        )

    _assert_http_error(exc, 422, "CATALOGO_INVALIDO")


# ---------------------------------------------------------------------------
# CLI-12 · Eliminar dirección (baja lógica)
# ---------------------------------------------------------------------------


def test_cli12_eliminar_direccion_caso_feliz(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)

    dir_actual = _direccion_row(id_direccion=5, es_principal=False)
    monkeypatch.setattr(repository, "obtener_direccion", lambda c, cid, did: dir_actual)
    monkeypatch.setattr(
        repository, "eliminar_direccion_logica", lambda c, cid, did, **kwargs: None
    )

    # No lanza excepción
    service.eliminar_direccion(conn, 10, 5, 12, "192.0.2.10")
    AVISO_DATOS.assert_called_once_with(conn, 10, ("direccion",))


def test_cli12_eliminar_direccion_principal_activa_409(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)

    dir_actual = _direccion_row(id_direccion=5, es_principal=True, estado="Activo")
    monkeypatch.setattr(repository, "obtener_direccion", lambda c, cid, did: dir_actual)

    with pytest.raises(service.HTTPException) as exc:
        service.eliminar_direccion(conn, 10, 5, 12, "192.0.2.10")

    _assert_http_error(exc, 409, "NO_SE_PUEDE_ELIMINAR_PRINCIPAL")


def test_cli12_eliminar_direccion_cliente_no_existe(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_no_existe(monkeypatch)

    with pytest.raises(service.HTTPException) as exc:
        service.eliminar_direccion(conn, 999, 5, 12, "192.0.2.10")

    _assert_http_error(exc, 404, "CLIENTE_NO_ENCONTRADO")


def test_cli12_eliminar_direccion_no_encontrada(monkeypatch):
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)
    monkeypatch.setattr(repository, "obtener_direccion", lambda c, cid, did: None)

    with pytest.raises(service.HTTPException) as exc:
        service.eliminar_direccion(conn, 10, 999, 12, "192.0.2.10")

    _assert_http_error(exc, 404, "DIRECCION_NO_ENCONTRADA")


def test_cli12_eliminar_direccion_principal_inactiva_ok(monkeypatch):
    """Una dirección principal con estado Inactivo SÍ se puede eliminar."""
    conn = _fake_conn()
    _patch_cliente_existe(monkeypatch)

    dir_actual = _direccion_row(id_direccion=5, es_principal=True, estado="Inactivo")
    monkeypatch.setattr(repository, "obtener_direccion", lambda c, cid, did: dir_actual)
    monkeypatch.setattr(
        repository, "eliminar_direccion_logica", lambda c, cid, did, **kwargs: None
    )

    # No lanza excepción
    service.eliminar_direccion(conn, 10, 5, 12, "192.0.2.10")


# CLI-13 / CLI-14 · Riesgo: respuestas SQL programadas, sin BD ni sockets.
def _payload_riesgo_create(**overrides: Any) -> RiesgoCreate:
    return RiesgoCreate(**{"es_pep": False, "antecedentes": [], **overrides})


def _riesgo_row(**overrides: Any) -> dict[str, Any]:
    return {
        "nivel_riesgo_laft": "Bajo",
        "es_pep": False,
        "resultado_evaluacion": "Aprobado",
        "tiene_antecedentes": False,
        "id_tipo_antecedente": None,
        "observaciones": None,
        "id_evaluacion": 20,
        "id_cliente": 10,
        "fecha_evaluacion": datetime(2026, 11, 3, 15, tzinfo=UTC),
        "evaluador": 1,
        "es_vigente": True,
        "estado_cliente": "Activo",
        **overrides,
    }


class _RiesgoConn(_FakeConn):
    """Respuestas de SQL Server; no implementa ni prueba el trigger real."""

    def __init__(self, respuestas: list[list[dict[str, Any]]]) -> None:
        super().__init__()
        self.respuestas = respuestas.copy()
        self.consultas: list[tuple[str, dict[str, Any]]] = []

    def execute(self, statement: Any, params: dict[str, Any]) -> MagicMock:
        self.consultas.append((str(statement), params))
        resultado = MagicMock()
        resultado.mappings.return_value = self.respuestas.pop(0)
        return resultado


_PRIMERA = [{"evaluado": 0, "id_apertura": None}]
_INTENTO = [{"id_intento": 5}]


@pytest.mark.parametrize(
    ("estado_inicial", "estado_final"),
    [("Pendiente", "Activo"), ("Activo", "Activo"), ("Bloqueado", "Bloqueado")],
)
def test_cli13_sin_antecedentes_calcula_aprobado_bajo(
    estado_inicial: str, estado_final: str, monkeypatch
):
    parametro = MagicMock(return_value=36)
    monkeypatch.setattr(service.general, "valor", parametro)
    fila = _riesgo_row(estado_cliente=estado_final)
    db = _RiesgoConn(
        [
            [{"id_cliente": 10, "estado": estado_inicial}],
            _PRIMERA,
            _INTENTO,
            [{"id_evaluacion": 20}],
            [fila],
            [],
            [],
        ]
    )
    riesgo = service.registrar_evaluacion_riesgo(
        cast(Connection, db), 10, _payload_riesgo_create(), 1, "192.0.2.10"
    )

    assert isinstance(riesgo, RiesgoRegistrado)
    assert riesgo.estado_cliente == estado_final
    assert riesgo.id_evaluacion == 20
    assert (db.commits, db.rollbacks) == (1, 0)
    assert not db.respuestas
    estado_sql, _ = db.consultas[1]
    assert "Clientes.RiesgoEvaluacionIntento" in estado_sql
    intento_sql, intento_params = db.consultas[2]
    assert "INSERT INTO Clientes.RiesgoEvaluacionIntento" in intento_sql
    assert intento_params == {"id_cliente": 10, "id_apertura": None, "evaluador": 1}
    insert_sql, insert_params = db.consultas[3]
    assert "OUTPUT INSERTED.IdEvaluacion INTO" in insert_sql
    assert "DATEADD(month, :meses_vigencia" in insert_sql
    assert insert_params["nivel_riesgo_laft"] == "Bajo"
    assert insert_params["resultado_evaluacion"] == "Aprobado"
    assert insert_params["tiene_antecedentes"] is False
    assert insert_params["id_tipo_antecedente"] is None
    assert "antecedentes" not in insert_params
    parametro.assert_called_once_with(
        db, "CLI_RIESGO_VIGENCIA_BAJO_MESES", insert_params["fecha_operativa"]
    )
    historial_sql, historial_params = db.consultas[5]
    assert "INSERT INTO Clientes.ClientesHis" in historial_sql
    assert historial_params["direccion_ip"] == "192.0.2.10"
    vinculo_sql, vinculo_params = db.consultas[6]
    assert "UPDATE Clientes.RiesgoEvaluacionIntento" in vinculo_sql
    assert vinculo_params["id_intento"] == 5
    assert vinculo_params["id_evaluacion"] == 20


def test_cli13_varios_antecedentes_guarda_todos_y_rechaza_por_el_mas_grave(
    monkeypatch,
):
    parametro = MagicMock(return_value=12)
    monkeypatch.setattr(service.general, "valor", parametro)
    observaciones = "Revisión 'Observado'; -- texto sin interpolar"
    payload = _payload_riesgo_create(
        antecedentes=[7, 3, 2], observaciones=observaciones
    )
    tipos = [
        {
            "id_tipo_antecedente": 2,
            "categoria": "EnRevision",
            "impide_vinculacion": False,
        },
        {"id_tipo_antecedente": 3, "categoria": "Critico", "impide_vinculacion": False},
        {
            "id_tipo_antecedente": 7,
            "categoria": "EnRevision",
            "impide_vinculacion": False,
        },
    ]
    fila = _riesgo_row(
        nivel_riesgo_laft="Alto",
        resultado_evaluacion="Rechazado",
        tiene_antecedentes=True,
        id_tipo_antecedente=3,
        antecedentes_csv="7,2,3",
        estado_cliente="Bloqueado",
    )
    db = _RiesgoConn(
        [
            [{"id_cliente": 10, "estado": "Activo"}],
            _PRIMERA,
            tipos,
            [{"impide_vinculacion": False}],
            _INTENTO,
            [{"id_evaluacion": 20}],
            [],
            [],
            [],
            [fila],
            [],
            [],
        ]
    )
    riesgo = service.registrar_evaluacion_riesgo(
        cast(Connection, db), 10, payload, 12, "192.0.2.10"
    )

    assert isinstance(riesgo, RiesgoRegistrado)
    assert riesgo.resultado_evaluacion == "Rechazado"
    assert riesgo.antecedentes == [2, 3, 7]
    tipos_sql, tipos_params = db.consultas[2]
    assert "Estado = 'Activo'" in tipos_sql
    assert "IN (__[POSTCOMPILE_ids])" in tipos_sql
    assert tipos_params == {"ids": [7, 3, 2]}
    insert_sql, insert_params = db.consultas[5]
    assert observaciones not in insert_sql
    assert insert_params["observaciones"] == observaciones
    assert insert_params["nivel_riesgo_laft"] == "Alto"
    assert insert_params["resultado_evaluacion"] == "Rechazado"
    assert insert_params["id_tipo_antecedente"] == 3
    assert [db.consultas[i][1]["id_tipo"] for i in (6, 7, 8)] == [2, 3, 7]
    assert all("RiesgoClienteAntecedente" in db.consultas[i][0] for i in (6, 7, 8))
    parametro.assert_called_once_with(
        db, "CLI_RIESGO_VIGENCIA_ALTO_MESES", insert_params["fecha_operativa"]
    )


@pytest.mark.parametrize(
    ("tipos", "pep", "esperado"),
    [
        ([], False, ("Bajo", "Aprobado", None)),
        ([], True, ("Alto", "Aprobado", None)),
        (
            [(4, "EnRevision", False), (2, "EnRevision", False)],
            False,
            ("Medio", "Observado", 2),
        ),
        ([(4, "EnRevision", False)], True, ("Alto", "Observado", 4)),
        (
            [(4, "EnRevision", True), (2, "EnRevision", False)],
            False,
            ("Alto", "Rechazado", 4),
        ),
        (
            [(9, "Critico", False), (5, "Critico", True)],
            False,
            ("Alto", "Rechazado", 5),
        ),
    ],
)
def test_calculo_de_riesgo_segun_el_catalogo(tipos, pep, esperado):
    filas = [
        {"id_tipo_antecedente": i, "categoria": c, "impide_vinculacion": impide}
        for i, c, impide in tipos
    ]
    assert service.calcular_evaluacion_riesgo(filas, pep) == esperado


def test_cli13_ya_evaluado_exige_reevaluacion_autorizada(monkeypatch):
    insertar = MagicMock()
    monkeypatch.setattr(repository, "insertar_evaluacion_riesgo", insertar)
    db = _RiesgoConn(
        [
            [{"id_cliente": 10, "estado": "Activo"}],
            [{"evaluado": 1, "id_apertura": None}],
        ]
    )
    with pytest.raises(service.HTTPException) as exc:
        service.registrar_evaluacion_riesgo(
            cast(Connection, db), 10, _payload_riesgo_create(), 1, "192.0.2.10"
        )
    _assert_http_error(exc, 409, "REEVALUACION_REQUERIDA")
    insertar.assert_not_called()
    assert len(db.consultas) == 2
    assert (db.commits, db.rollbacks) == (0, 1)


def test_cli13_reevaluacion_autorizada_consume_la_apertura(monkeypatch):
    monkeypatch.setattr(service.general, "valor", lambda *_: 36)
    db = _RiesgoConn(
        [
            [{"id_cliente": 10, "estado": "Activo"}],
            [{"evaluado": 1, "id_apertura": 8}],
            _INTENTO,
            [{"id_evaluacion": 21}],
            [_riesgo_row(id_evaluacion=21)],
            [],
            [],
        ]
    )
    service.registrar_evaluacion_riesgo(
        cast(Connection, db), 10, _payload_riesgo_create(), 1, "192.0.2.10"
    )
    assert db.consultas[2][1]["id_apertura"] == 8


@pytest.mark.parametrize("devueltos", [[], [{"id_tipo_antecedente": 2}]])
def test_cli13_antecedente_inexistente_o_inactivo_422(devueltos):
    db = _RiesgoConn([[{"id_cliente": 10, "estado": "Activo"}], _PRIMERA, devueltos])
    with pytest.raises(service.HTTPException) as exc:
        service.registrar_evaluacion_riesgo(
            cast(Connection, db),
            10,
            _payload_riesgo_create(antecedentes=[2, 999]),
            1,
            "192.0.2.10",
        )
    _assert_http_error(exc, 422, "CATALOGO_INVALIDO")
    assert len(db.consultas) == 3
    assert db.commits == 0 and db.rollbacks == 1


@pytest.mark.parametrize(
    ("cliente", "status", "code"),
    [
        (None, 404, "CLIENTE_NO_ENCONTRADO"),
        ({"id_cliente": 10, "estado": "Eliminado"}, 409, "CLIENTE_ELIMINADO"),
    ],
)
def test_cli13_cliente_invalido(cliente, status, code):
    db = _RiesgoConn([[cliente] if cliente else []])
    with pytest.raises(service.HTTPException) as exc:
        service.registrar_evaluacion_riesgo(
            cast(Connection, db), 10, _payload_riesgo_create(), 1, "192.0.2.10"
        )
    _assert_http_error(exc, status, code)
    assert len(db.consultas) == 1
    assert db.commits == 0 and db.rollbacks == 1


@pytest.mark.parametrize("etapa", ["insertar", "leer", "auditar", "commit"])
def test_cli13_revierte_transaccion_ante_fallos(etapa, monkeypatch):
    monkeypatch.setattr(service.general, "valor", lambda *_: 36)

    class _FallaConn(_RiesgoConn):
        def execute(self, statement: Any, params: dict[str, Any]) -> MagicMock:
            if len(self.consultas) == {"insertar": 3, "leer": 4, "auditar": 5}.get(
                etapa, -1
            ):
                raise RuntimeError("Fallo simulado")
            return super().execute(statement, params)

        def commit(self) -> None:
            if etapa == "commit":
                raise RuntimeError("Fallo simulado")
            super().commit()

    db = _FallaConn(
        [
            [{"id_cliente": 10, "estado": "Pendiente"}],
            _PRIMERA,
            _INTENTO,
            [{"id_evaluacion": 20}],
            [_riesgo_row()],
            [],
            [],
        ]
    )
    with pytest.raises(RuntimeError, match="Fallo simulado"):
        service.registrar_evaluacion_riesgo(
            cast(Connection, db), 10, _payload_riesgo_create(), 1, "192.0.2.10"
        )
    assert (db.commits, db.rollbacks) == (0, 1)


@pytest.mark.parametrize("respuestas", [[[]], [[{"id_evaluacion": 20}], []]])
def test_cli13_no_confirma_si_no_se_recupera_la_evaluacion(respuestas, monkeypatch):
    monkeypatch.setattr(service.general, "valor", lambda *_: 36)
    db = _RiesgoConn(
        [[{"id_cliente": 10, "estado": "Pendiente"}], _PRIMERA, _INTENTO, *respuestas]
    )
    with pytest.raises(RuntimeError, match="evaluación"):
        service.registrar_evaluacion_riesgo(
            cast(Connection, db), 10, _payload_riesgo_create(), 1, "192.0.2.10"
        )
    assert (db.commits, db.rollbacks) == (0, 1)


def test_cli14_historial_ordenado_vigencia_y_antecedentes():
    filas = [
        _riesgo_row(antecedentes_csv="5,2"),
        _riesgo_row(id_evaluacion=19, es_vigente=False),
        _riesgo_row(
            id_evaluacion=18,
            fecha_evaluacion=datetime(2026, 11, 2, 15, tzinfo=UTC),
            es_vigente=False,
        ),
    ]
    db = _RiesgoConn([[{"id_cliente": 10, "estado": "Activo"}], filas])
    historial = service.listar_evaluaciones_riesgo(cast(Connection, db), 10)
    assert [r.id_evaluacion for r in historial] == [20, 19, 18]
    assert [r.es_vigente for r in historial] == [True, False, False]
    assert [r.antecedentes for r in historial] == [[2, 5], [], []]
    sql, params = db.consultas[1]
    assert "ORDER BY r.FechaEvaluacion DESC, r.IdEvaluacion DESC" in sql
    assert "STRING_AGG" in sql
    assert params == {
        "id_cliente": 10,
        "id_evaluacion": None,
        "solo_vigente": False,
    }
    assert (db.commits, db.rollbacks) == (0, 0)


@pytest.mark.parametrize("estado", ["Activo", "Eliminado"])
def test_cli14_historial_vacio(estado):
    db = _RiesgoConn([[{"id_cliente": 10, "estado": estado}], []])
    assert service.listar_evaluaciones_riesgo(cast(Connection, db), 10) == []


def test_cli14_cliente_no_encontrado_404():
    db = _RiesgoConn([[]])
    with pytest.raises(service.HTTPException) as exc:
        service.listar_evaluaciones_riesgo(cast(Connection, db), 999)
    _assert_http_error(exc, 404, "CLIENTE_NO_ENCONTRADO")


@pytest.mark.parametrize(
    "entrada",
    [
        # El nivel y el resultado ya no se eligen: enviarlos es un error.
        {"esPEP": False, "nivelRiesgoLAFT": "Bajo"},
        {"esPEP": False, "resultadoEvaluacion": "Aprobado"},
        {"esPEP": False, "tieneAntecedentes": True},
        {"antecedentes": []},
        {"esPEP": False, "antecedentes": [2, 2]},
        {"esPEP": False, "antecedentes": [0]},
        {"esPEP": False, "antecedentes": list(range(1, 32))},
        {"esPEP": False, "observaciones": "x" * 251},
    ],
)
def test_riesgo_rechaza_valores_fuera_del_contrato(entrada):
    with pytest.raises(ValidationError):
        RiesgoCreate.model_validate(entrada)


def test_riesgo_aliases_y_limite_observaciones():
    payload = RiesgoCreate.model_validate(
        {"esPEP": True, "antecedentes": [3, 1], "observaciones": "x" * 250}
    )
    assert payload.es_pep is True
    assert payload.antecedentes == [3, 1]
    serializado = payload.model_dump(by_alias=True)
    assert serializado["esPEP"] is True
    assert "nivelRiesgoLAFT" not in serializado


def test_riesgo_contrato_openapi_sin_sockets():
    from app.core.api.errors import ProblemDetailsRoute

    contrato = app.openapi()
    path = contrato["paths"]["/api/v1/clientes/{idCliente}/evaluaciones-riesgo"]
    for metodo, operacion, status in [
        ("post", "CLI13", "201"),
        ("get", "CLI14", "200"),
    ]:
        assert path[metodo]["operationId"] == operacion
        assert status in path[metodo]["responses"]
        assert "application/problem+json" in path[metodo]["responses"]["404"]["content"]
    assert path["post"]["x-roles"] == ["ASESOR", "SUPERVISOR", "ADMIN"]
    assert "AUDITOR" in path["get"]["x-roles"]
    assert "AUDITOR" not in path["post"]["x-roles"]
    cuerpo = contrato["components"]["schemas"]["RiesgoCreate"]
    assert set(cuerpo["properties"]) == {"esPEP", "antecedentes", "observaciones"}
    rutas = [
        r
        for r in router._riesgo_router.routes
        if isinstance(r, ProblemDetailsRoute) and "evaluaciones-riesgo" in r.path
    ]
    assert len(rutas) == 4


def test_cli13_router_propaga_evaluador_e_ip(monkeypatch):
    from starlette.requests import Request

    registrar = MagicMock(return_value=service.RiesgoRegistrado(**_riesgo_row()))
    monkeypatch.setattr(service, "registrar_evaluacion_riesgo", registrar)
    request = Request(
        {
            "type": "http",
            "client": ("198.51.100.4", 1234),
            # ASVS 4.1.3: el cliente no puede fijar su IP con X-Forwarded-For
            "headers": [(b"x-forwarded-for", b"192.0.2.10, 192.0.2.20")],
        }
    )
    conn = _fake_conn()
    payload = _payload_riesgo_create()
    resultado = router.registrar_evaluacion_riesgo(
        10, payload, request, Response(), _usuario_historial("ASESOR"), 7, conn
    )
    assert registrar.call_args.args == (conn, 10, payload, 7, "198.51.100.4")
    # E5-06: solicitar a la cola CLI-RIESGO (clientes PEP)
    assert callable(registrar.call_args.kwargs["solicitar"])
    assert isinstance(resultado, RiesgoRegistrado)
    assert resultado.es_vigente is True


@pytest.mark.parametrize(
    ("estado", "puede", "motivo"),
    [
        ({"evaluado": False, "id_apertura": None}, True, "PRIMERA_EVALUACION"),
        ({"evaluado": True, "id_apertura": 4}, True, "REEVALUACION_AUTORIZADA"),
        ({"evaluado": True, "id_apertura": None}, False, "REQUIERE_REEVALUACION"),
    ],
)
def test_estado_evaluacion_riesgo(monkeypatch, estado, puede, motivo):
    _patch_cliente_existe(monkeypatch)
    monkeypatch.setattr(repository, "estado_evaluacion_riesgo", lambda _c, _i: estado)
    resultado = service.estado_evaluacion_riesgo(_fake_conn(), 10)
    assert (resultado.puede_evaluar, resultado.motivo) == (puede, motivo)


@pytest.mark.parametrize(
    ("estado", "code"),
    [
        ({"evaluado": False, "id_apertura": None}, "SIN_EVALUACION_PREVIA"),
        ({"evaluado": True, "id_apertura": 4}, "REEVALUACION_ABIERTA"),
    ],
)
def test_reevaluacion_solo_si_ya_fue_evaluado_y_sin_apertura(monkeypatch, estado, code):
    _patch_cliente_existe(monkeypatch)
    monkeypatch.setattr(repository, "estado_evaluacion_riesgo", lambda _c, _i: estado)
    solicitar = MagicMock()
    conn = _FakeConn()
    with pytest.raises(service.HTTPException) as exc:
        service.solicitar_reevaluacion_riesgo(
            cast(Connection, conn),
            10,
            "Nueva información del cliente",
            7,
            "1.1.1.1",
            solicitar,
        )
    _assert_http_error(exc, 409, code)
    solicitar.assert_not_called()
    assert conn.rollbacks == 1


def test_reevaluacion_va_a_la_cola_con_motivo(monkeypatch):
    _patch_cliente_existe(monkeypatch)
    monkeypatch.setattr(
        repository,
        "estado_evaluacion_riesgo",
        lambda _c, _i: {"evaluado": True, "id_apertura": None},
    )
    from app.modules.aprobaciones.contratos import SolicitudAceptada

    solicitar = MagicMock(return_value=SolicitudAceptada(id_solicitud=31))
    resultado = service.solicitar_reevaluacion_riesgo(
        _fake_conn(), 10, "Nueva información del cliente", 7, "1.1.1.1", solicitar
    )
    assert resultado.id_solicitud == 31
    assert solicitar.call_args.args[0] == {
        "motivo": "Nueva información del cliente",
        "solicitadoPor": 7,
        "direccionIp": "1.1.1.1",
    }


def _cliente_row(**overrides: Any) -> dict[str, Any]:
    datos = _payload_natural_valido().model_dump(exclude={"direccion"})
    return {
        **datos,
        "id_cliente": 10,
        "estado": "Activo",
        "fecha_consentimiento": datetime(2026, 11, 3, 15, tzinfo=UTC),
        "fecha_registro": datetime(2026, 11, 3, 15, tzinfo=UTC),
        "creado_por": 1,
        **overrides,
    }


def _perfil_mock(**overrides: Any) -> dict[str, Any]:
    return {
        "cuentas": [
            {
                "id_cuenta": 30,
                "numero_cuenta": "100200300401",
                "id_cliente": 10,
                "id_agencia": "001",
                "id_producto": 1,
                "tipo_cuenta": "Ahorro",
                "id_moneda": 840,
                "saldo": "150.25",
                "saldo_retenido": "20.00",
                "saldo_disponible": "130.25",
                "estado": "ACTIVA",
                "fecha_apertura": datetime(2026, 11, 1, 15, tzinfo=UTC),
            }
        ],
        "tarjetas": [
            {
                "id_tarjeta": 40,
                "token_tarjeta": "TOKEN_FICTICIO",
                "numero_enmascarado": "************1234",
                "tipo_tarjeta": "Debito",
                "nombre_tarjeta": "MARIA LOPEZ",
                "id_cliente": 10,
                "id_cuenta": 30,
                "id_producto": 2,
                "estado_actual": "Activa",
                "es_extension": False,
                "id_tarjeta_titular": None,
                "pin_asignado": True,
                "fecha_emision": date(2026, 11, 1),
                "fecha_expiracion": date(2030, 11, 1),
            }
        ],
        "creditos": [
            {
                "id_solicitud": 50,
                "numero_solicitud": "SOL-50",
                "tipo_credito": "Consumo",
                "monto_desembolsado": "1000.00",
                "saldo_capital": "500.00",
                "proxima_cuota": date(2026, 12, 1),
                "estado": "DESEMBOLSADA",
            }
        ],
        **overrides,
    }


def _assert_solo_lectura(db: _RiesgoConn) -> None:
    assert not db.respuestas
    assert (db.commits, db.rollbacks) == (0, 0)
    assert all(
        palabra not in sql.upper()
        for sql, _ in db.consultas
        for palabra in ("INSERT ", "UPDATE ", "DELETE ")
    )


def test_cli03_filtros_combinados_y_direcciones_en_lote():
    db = _RiesgoConn(
        [
            [_cliente_row(total=2), _cliente_row(id_cliente=11, total=2)],
            [
                _direccion_row(id_cliente=10),
                _direccion_row(id_cliente=10, id_direccion=2),
            ],
        ]
    )
    resultado = service.listar_clientes(
        cast(Connection, db),
        ClienteBusqueda(
            nombre="María",
            identificacion=CEDULA_VALIDA_1,
            tipo_cliente="Natural",
            estado="Activo",
        ),
    )
    assert (resultado.page, resultado.page_size, resultado.total) == (1, 20, 2)
    assert [c.id_cliente for c in resultado.items] == [10, 11]
    assert [d.id_direccion for d in resultado.items[0].direcciones] == [1, 2]
    assert resultado.items[1].direcciones == []
    sql, params = db.consultas[0]
    assert params["nombre_inicio"] == "MARÍA%"
    assert params["identificacion"] == CEDULA_VALIDA_1
    assert params["tipo_cliente"] == "Natural"
    assert params["estado"] == "Activo"
    assert "Identificacion = :identificacion" in sql
    assert "TipoCliente = :tipo_cliente" in sql
    assert "Estado = :estado" in sql
    assert "NombreBusqueda LIKE :nombre_inicio" in sql
    assert db.consultas[1][1] == {"ids_clientes": [10, 11], "solo_activas": False}
    assert resultado.model_dump(by_alias=True)["pageSize"] == 20
    _assert_solo_lectura(db)


@pytest.mark.parametrize("q", ["Lopez", "1710", "Empresa", "' OR 1=1 --"])
def test_cli03_q_usa_parametros_ligados(q):
    db = _RiesgoConn([[{"id_cliente": None, "total": 0}]])
    resultado = service.listar_clientes(cast(Connection, db), ClienteBusqueda(nombre=q))
    sql, params = db.consultas[0]
    assert params["nombre_inicio"] == repository.patron_inicio(q)
    assert (params["campo"], params["direccion"]) == ("IdCliente", "asc")
    assert q not in sql
    assert resultado.items == []
    assert resultado.total == 0
    _assert_solo_lectura(db)


@pytest.mark.parametrize(("page", "page_size", "total"), [(1, 20, 0), (3, 2, 4)])
def test_cli03_pagina_vacia_conserva_total(page, page_size, total):
    db = _RiesgoConn([[{"id_cliente": None, "total": total}]])
    resultado = service.listar_clientes(
        cast(Connection, db),
        ClienteBusqueda(estado="Activo", page=page, page_size=page_size),
    )
    assert resultado.items == []
    assert (resultado.page, resultado.page_size, resultado.total) == (
        page,
        page_size,
        total,
    )
    params = db.consultas[0][1]
    assert params["offset"] == (page - 1) * page_size
    assert params["limite"] == page * page_size
    _assert_solo_lectura(db)


@pytest.mark.parametrize("campo", list(service.CAMPOS_ORDEN_CLIENTES))
@pytest.mark.parametrize("direccion", ["asc", "desc"])
def test_cli03_orden_valido_y_paginacion(campo, direccion):
    db = _RiesgoConn([[_cliente_row(total=7)], []])
    resultado = service.listar_clientes(
        cast(Connection, db),
        ClienteBusqueda(
            estado="Activo", page=2, page_size=3, sort=f"{campo},{direccion}"
        ),
    )
    sql, params = db.consultas[0]
    assert params["campo"] == service.CAMPOS_ORDEN_CLIENTES[campo]
    assert params["direccion"] == direccion
    assert (params["offset"], params["limite"]) == (3, 6)
    assert f":campo = '{params['campo']}' AND :direccion = '{direccion}'" in sql
    assert "IdCliente ASC" in sql
    assert (resultado.page, resultado.page_size, resultado.total) == (2, 3, 7)
    _assert_solo_lectura(db)


@pytest.mark.parametrize(
    "sort",
    [
        "",
        "nombres",
        "nombres,",
        ",asc",
        "nombres,ASC",
        "nombres,otro",
        "desconocido,asc",
        "nombres,asc,desc",
        "nombres; DROP TABLE Cliente,asc",
        "nombres,desc;--",
        " nombres,asc",
    ],
)
def test_cli03_sort_invalido_400_antes_de_consultar(sort):
    db = _RiesgoConn([])
    with pytest.raises(service.HTTPException) as exc:
        service.listar_clientes(
            cast(Connection, db), ClienteBusqueda(estado="Activo", sort=sort)
        )
    _assert_http_error(exc, 400, "SORT_INVALIDO")
    assert db.consultas == []


@pytest.mark.parametrize("direcciones", [[], [_direccion_row(id_cliente=10)]])
def test_cli04_detalle_solicita_solo_direcciones_activas(direcciones):
    db = _RiesgoConn([[_cliente_row(total=1)], direcciones])
    cliente = service.obtener_cliente(cast(Connection, db), 10)
    assert cliente.id_cliente == 10
    assert len(cliente.direcciones) == len(direcciones)
    assert all(d.estado == "Activo" for d in cliente.direcciones)
    assert db.consultas[0][1]["id_cliente"] == 10
    sql, params = db.consultas[1]
    assert "Estado = 'Activo'" in sql
    assert params == {"ids_clientes": [10], "solo_activas": True}
    _assert_solo_lectura(db)


@pytest.mark.parametrize(
    "consulta", [service.obtener_cliente, service.obtener_perfil_cliente]
)
def test_consulta_cliente_inexistente_404_sin_consultar_productos(consulta):
    db = _RiesgoConn([[{"id_cliente": None, "total": 0}]])
    with pytest.raises(service.HTTPException) as exc:
        consulta(cast(Connection, db), 999)
    _assert_http_error(exc, 404, "CLIENTE_NO_ENCONTRADO")
    assert len(db.consultas) == 1
    _assert_solo_lectura(db)


@pytest.mark.parametrize("con_productos", [True, False])
def test_cli08_perfil_integral_con_y_sin_productos(con_productos):
    productos = (
        _perfil_mock()
        if con_productos
        else _perfil_mock(cuentas=[], tarjetas=[], creditos=[])
    )
    riesgos = [_riesgo_row()] if con_productos else []
    db = _RiesgoConn(
        [
            [_cliente_row(total=1)],
            [_direccion_row(id_cliente=10)],
            riesgos,
            productos["cuentas"],
            productos["tarjetas"],
            productos["creditos"],
        ]
    )
    perfil = service.obtener_perfil_cliente(cast(Connection, db), 10)
    assert perfil.cliente.id_cliente == 10
    assert [d.estado for d in perfil.cliente.direcciones] == ["Activo"]
    assert db.consultas[1][1]["solo_activas"] is True
    riesgo_sql, riesgo_params = db.consultas[2]
    assert "r.EsVigente = 1" in riesgo_sql
    assert riesgo_params["solo_vigente"] is True
    for (sql, params), tabla in zip(
        db.consultas[3:],
        ["Cuentas.Cuenta", "Tarjeta.Tarjeta", "Credito.CreditoSolicitud"],
        strict=True,
    ):
        assert tabla in sql
        if tabla == "Cuentas.Cuenta":
            # CLI-08 mantiene el perfil de la entidad. Caja acota por agencia.
            assert params == {"id_cliente": 10, "agencia": None}
            assert "c.IdAgencia = :agencia" in sql
            assert "SESSION_CONTEXT(N'IdEntidad')" in sql
        else:
            assert params == {"id_cliente": 10}
        assert ":id_cliente" in sql
    assert "RTRIM(NumeroEnmascarado)" in db.consultas[4][0]
    assert "HashNumeroTarjeta" not in db.consultas[4][0]
    cuenta_sql = db.consultas[3][0]
    assert "tp.IdTipoProducto=p.IdTipoProducto" in cuenta_sql
    assert "WHEN tp.Codigo='CERTIFICADO_APORTACION' THEN tp.Codigo" in cuenta_sql
    assert "ELSE p.TipoCuenta END AS tipo_cuenta" in cuenta_sql
    assert "IdMoneda" not in db.consultas[3][0]
    assert "LEFT JOIN Credito.CreditoResumen" in db.consultas[5][0]
    serializado = perfil.model_dump(mode="json", by_alias=True)
    if con_productos:
        assert perfil.cuentas[0].id_moneda == 840
        assert perfil.riesgo_vigente is not None
        assert perfil.riesgo_vigente.id_evaluacion == 20
        assert serializado["riesgoVigente"]["nivelRiesgoLAFT"] == "Bajo"
        assert serializado["cuentas"][0]["saldoDisponible"] == 130.25
        assert serializado["tarjetas"][0]["numeroEnmascarado"] == "************1234"
        assert serializado["creditos"][0]["saldoCapital"] == 500.0
        assert "pan" not in {k.lower() for k in serializado["tarjetas"][0]}
    else:
        assert serializado["riesgoVigente"] is None
        assert all(
            serializado[campo] == [] for campo in ("cuentas", "tarjetas", "creditos")
        )
    _assert_solo_lectura(db)


def test_cli08_solicitud_sin_desembolso_admite_resumen_nulo():
    productos = _perfil_mock()
    credito = productos["creditos"][0]
    credito.update(monto_desembolsado=None, saldo_capital=None, proxima_cuota=None)
    db = _RiesgoConn([[_cliente_row(total=1)], [], [], [], [], [credito]])
    perfil = service.obtener_perfil_cliente(cast(Connection, db), 10)
    assert len(perfil.creditos) == 1
    assert perfil.creditos[0].monto_desembolsado is None
    assert perfil.creditos[0].saldo_capital is None
    assert perfil.creditos[0].proxima_cuota is None
    _assert_solo_lectura(db)


def test_consultas_contrato_openapi_sin_sockets():
    from app.core.api.errors import ProblemDetailsRoute

    contrato = app.openapi()
    for metodo, sufijo, operacion, modelo, roles in [
        ("post", "/busqueda", "CLI03", "PageCliente", router._ROLES_CONSULTA),
        ("get", "/{idCliente}", "CLI04", "ClienteDetalle", router._ROLES_CONSULTA),
        (
            "get",
            "/{idCliente}/perfil",
            "CLI08",
            "ClientePerfil",
            ["ASESOR", "SUPERVISOR", "ADMIN"],
        ),
    ]:
        ruta = contrato["paths"][f"/api/v1/clientes{sufijo}"][metodo]
        assert ruta["operationId"] == operacion
        assert ruta["x-roles"] == roles
        respuesta = ruta["responses"]["200"]["content"]["application/json"]["schema"]
        assert respuesta["$ref"].endswith(f"/{modelo}")
        for status in ("400", "401", "403", "404"):
            assert "application/problem+json" in ruta["responses"][status]["content"]
    # E5-05: los filtros van en el cuerpo, nunca como parámetros de la URL.
    busqueda = contrato["paths"]["/api/v1/clientes/busqueda"]["post"]
    assert "parameters" not in busqueda
    assert busqueda["requestBody"]["content"]["application/json"]["schema"][
        "$ref"
    ].endswith("/ClienteBusqueda")
    assert "get" not in contrato["paths"].get("/api/v1/clientes", {})
    assert all(
        isinstance(r, ProblemDetailsRoute) for r in router._consultas_router.routes
    )


def _usuario_historial(*roles: str) -> Usuario:
    return Usuario(
        id_usuario="user_prueba",
        id_sesion="session_prueba",
        id_organizacion=None,
        nombre="Usuario de prueba",
        email="auditor@example.ec",
        roles=roles,
        permisos=permisos_de(roles),
        id_agencia=None,
    )


def _historial_row(**overrides: Any) -> dict[str, Any]:
    return {
        "id_historial": 1,
        "tipo_operacion": "U",
        "campo_modificado": "Email",
        # El esquema SQL Server consultado no almacena ValorAnterior.
        "valor_anterior": None,
        "modificado_por": 12,
        "direccion_ip": "192.0.2.10",
        "fecha_modificacion": datetime(2026, 11, 4, 15, tzinfo=UTC),
        "observaciones": "Actualización de datos",
        "total": 1,
        **overrides,
    }


@pytest.mark.parametrize("estado", ["Activo", "Eliminado"])
def test_cli07_historial_y_aliases_sin_excluir_eliminados(estado):
    db = _RiesgoConn([[{"id_cliente": 10, "estado": estado}], [_historial_row()]])
    resultado = service.listar_historial_cliente(cast(Connection, db), 10)
    assert len(resultado.items) == resultado.total == 1
    assert (resultado.page, resultado.page_size) == (1, 20)
    item = resultado.model_dump(by_alias=True)["items"][0]
    assert item["direccionIP"] == "192.0.2.10"
    assert "direccionIp" not in item
    assert item["valorAnterior"] is None
    sql, params = db.consultas[1]
    assert "WHERE IdCliente = :id_cliente" in sql
    # E5-04: antes/después y solicitud en columnas propias de ClientesHis.
    assert "ValorAnterior AS valor_anterior_columna" in sql
    assert "ValorNuevo AS valor_nuevo" in sql
    assert "IdSolicitud AS id_solicitud" in sql
    assert "Estado" not in sql
    assert "IdHistorial DESC" in sql
    assert "ORDER BY p.numero_fila" in sql
    assert params == {
        "id_cliente": 10,
        "campo": "FechaModificacion",
        "direccion": "desc",
        "offset": 0,
        "limite": 20,
    }
    _assert_solo_lectura(db)


@pytest.mark.parametrize(("page", "total"), [(1, 0), (9, 3)])
def test_cli07_pagina_vacia_conserva_total(page, total):
    db = _RiesgoConn(
        [
            [{"id_cliente": 10, "estado": "Activo"}],
            [{"id_historial": None, "total": total}],
        ]
    )
    resultado = service.listar_historial_cliente(
        cast(Connection, db), 10, page=page, page_size=2
    )
    assert resultado.items == []
    assert resultado.total == total
    assert (resultado.page, resultado.page_size) == (page, 2)
    assert db.consultas[1][1]["offset"] == (page - 1) * 2
    assert db.consultas[1][1]["limite"] == page * 2
    assert "LEFT JOIN Historial" in db.consultas[1][0]
    _assert_solo_lectura(db)


def test_cli07_cliente_no_encontrado():
    db = _RiesgoConn([[]])
    with pytest.raises(service.HTTPException) as exc:
        service.listar_historial_cliente(cast(Connection, db), 999)
    _assert_http_error(exc, 404, "CLIENTE_NO_ENCONTRADO")
    assert len(db.consultas) == 1
    _assert_solo_lectura(db)


@pytest.mark.parametrize("id_cliente", [10, 11])
def test_cli07_propaga_filtro_de_cliente(id_cliente):
    db = _RiesgoConn(
        [[{"id_cliente": id_cliente, "estado": "Activo"}], [_historial_row()]]
    )
    service.listar_historial_cliente(cast(Connection, db), id_cliente)
    assert all(params["id_cliente"] == id_cliente for _, params in db.consultas)
    # Se comprueban parámetros y SQL, no la ejecución de filtros en SQL Server.
    _assert_solo_lectura(db)


@pytest.mark.parametrize(
    ("campo", "columna"),
    [
        ("idHistorial", "IdHistorial"),
        ("fechaModificacion", "FechaModificacion"),
        ("tipoOperacion", "TipoOperacion"),
        ("campoModificado", "CampoModificado"),
        ("modificadoPor", "ModificadoPor"),
    ],
)
@pytest.mark.parametrize("direccion", ["asc", "desc"])
def test_cli07_orden_permitido_y_desempate(campo, columna, direccion):
    db = _RiesgoConn([[{"id_cliente": 10, "estado": "Activo"}], [_historial_row()]])
    service.listar_historial_cliente(
        cast(Connection, db), 10, sort=f"{campo},{direccion}"
    )
    sql, params = db.consultas[1]
    assert (params["campo"], params["direccion"]) == (columna, direccion)
    assert f"THEN {columna} END {direccion.upper()}" in sql
    assert "IdHistorial DESC\n" in sql
    _assert_solo_lectura(db)


@pytest.mark.parametrize(
    "sort",
    [
        "",
        "fechaModificacion",
        "fechaModificacion,DESC",
        "fechaModificacion,desc,asc",
        "fechaModificacion, desc",
        "observaciones,asc",
        "IdHistorial,asc",
        "idHistorial; DROP TABLE Clientes.ClientesHis,asc",
    ],
)
def test_cli07_sort_invalido_no_consulta_bd(sort):
    db = _RiesgoConn([])
    with pytest.raises(service.HTTPException) as exc:
        service.listar_historial_cliente(cast(Connection, db), 10, sort=sort)
    _assert_http_error(exc, 400, "SORT_INVALIDO")
    assert db.consultas == []


@pytest.mark.parametrize(("page", "page_size"), [(0, 20), (1, 0), (1, 101)])
def test_cli07_paginacion_invalida_no_consulta_bd(page, page_size):
    db = _RiesgoConn([])
    with pytest.raises(service.HTTPException) as exc:
        service.listar_historial_cliente(
            cast(Connection, db), 10, page=page, page_size=page_size
        )
    _assert_http_error(exc, 422, "PAGINACION_INVALIDA")
    assert db.consultas == []


@pytest.mark.parametrize("rol", ["SUPERVISOR", "AUDITOR", "ADMIN"])
def test_cli07_autorizacion_admite_roles_del_contrato(rol):
    usuario = _usuario_historial(rol)
    autorizar = require_roles("SUPERVISOR", "AUDITOR", "ADMIN")
    assert autorizar(usuario) is usuario


@pytest.mark.parametrize("roles", [(), ("ASESOR",), ("CAJERO",)])
def test_cli07_autorizacion_rechaza_otros_roles(roles):
    autorizar = require_roles("SUPERVISOR", "AUDITOR", "ADMIN")
    with pytest.raises(service.HTTPException) as exc:
        autorizar(_usuario_historial(*roles))
    _assert_http_error(exc, 403, "SIN_PERMISO")


def test_cli07_router_propaga_argumentos(monkeypatch):
    esperado = PageClienteHistorial(items=[], page=3, page_size=7, total=0)
    listar = MagicMock(return_value=esperado)
    monkeypatch.setattr(service, "listar_historial_cliente", listar)
    conn = _fake_conn()
    resultado = router.listar_historial_cliente(
        10, _usuario_historial("AUDITOR"), conn, 3, 7, "idHistorial,asc"
    )
    assert resultado == esperado
    listar.assert_called_once_with(
        conn, 10, page=3, page_size=7, sort="idHistorial,asc"
    )


def test_cli07_openapi_y_sesion_obligatoria_sin_sockets():
    from fastapi.dependencies.models import Dependant

    from app.core.api.errors import ProblemDetailsRoute
    from app.core.security.auth import usuario_actual

    def llamadas(dependencia: Dependant) -> list[Any]:
        return [dependencia.call] + [
            llamada for hijo in dependencia.dependencies for llamada in llamadas(hijo)
        ]

    contrato = app.openapi()
    ruta = contrato["paths"]["/api/v1/clientes/{idCliente}/historial"]["get"]
    assert ruta["operationId"] == "CLI07"
    assert ruta["x-roles"] == ["SUPERVISOR", "AUDITOR", "ADMIN"]
    assert ruta["security"] == [{"APIKeyCookie": []}]
    assert "application/problem+json" in ruta["responses"]["404"]["content"]
    parametros = {p["name"]: p["schema"] for p in ruta["parameters"]}
    assert parametros["page"]["minimum"] == 1
    assert parametros["page"]["default"] == 1
    assert parametros["pageSize"]["minimum"] == 1
    assert parametros["pageSize"]["maximum"] == 100
    assert parametros["pageSize"]["default"] == 20
    esquema = contrato["components"]["schemas"]["ClienteHistorial"]
    assert "direccionIP" in esquema["properties"]
    assert "direccionIp" not in esquema["properties"]
    rutas = [
        r for r in router._edicion_router.routes if isinstance(r, ProblemDetailsRoute)
    ]
    assert len(rutas) == 3
    assert all(usuario_actual in llamadas(r.dependant) for r in rutas)


def test_cli05_patch_distingue_omision_de_null():
    assert ClienteUpdate().model_dump(exclude_unset=True) == {}
    payload = ClienteUpdate.model_validate({"nombreComercial": None})
    assert payload.model_fields_set == {"nombre_comercial"}
    assert payload.model_dump(exclude_unset=True) == {"nombre_comercial": None}


@pytest.mark.parametrize(
    "campo",
    [
        "genero",
        "codigoPaisNacionalidad",
        "tipoCliente",
        "estado",
        "desconocido",
        "modificadoPor",
        "roles",
        "direccionIP",
    ],
)
def test_cli05_rechaza_campos_fuera_del_contrato(campo):
    with pytest.raises(ValidationError):
        ClienteUpdate.model_validate({campo: "valor"})


@pytest.mark.parametrize("campo", ["nombres", "telefonoCelular", "email"])
def test_cli05_rechaza_null_en_campos_no_anulables(campo):
    with pytest.raises(ValidationError):
        ClienteUpdate.model_validate({campo: None})


@pytest.mark.parametrize(
    ("campo", "maximo"),
    [
        ("nombres", 250),
        ("apellidos", 250),
        ("razonSocial", 250),
        ("nombreComercial", 250),
        ("telefonoConvencional", 15),
        ("telefonoCelular", 15),
        ("email", 150),
    ],
)
def test_cli05_longitudes_coinciden_con_metadatos(campo, maximo):
    valor = "x" * maximo if campo != "email" else "x" * (maximo - 6) + "@a.com"
    ClienteUpdate.model_validate({campo: valor})
    with pytest.raises(ValidationError):
        ClienteUpdate.model_validate({campo: "x" + valor})


def test_cli05_estado_civil_de_catalogo():
    assert ClienteUpdate(estado_civil="Soltero").estado_civil == "Soltero"
    with pytest.raises(ValidationError):
        ClienteUpdate.model_validate({"estadoCivil": "Desconocido"})


@pytest.mark.parametrize("motivo", [None, "", " ", "\t\n", "x" * 501])
def test_cli06_rechaza_motivo_invalido(motivo):
    with pytest.raises(ValidationError):
        ClienteEstadoUpdate.model_validate({"estado": "Activo", "motivo": motivo})


def test_cli06_motivo_obligatorio_y_maximo_real():
    with pytest.raises(ValidationError):
        ClienteEstadoUpdate.model_validate({"estado": "Activo"})
    # E5-07: el motivo se guarda en Clientes.Cliente.MotivoEstado varchar(300).
    payload = ClienteEstadoUpdate(estado="Suspendido", motivo="x" * 300)
    assert len(payload.motivo) == 300
    with pytest.raises(ValidationError):
        ClienteEstadoUpdate(estado="Suspendido", motivo="x" * 301)


@pytest.mark.parametrize("email", ["sin-arroba", "a@", "a b@correo.ec", "a@correo"])
def test_cli05_formato_email_invalido(email):
    with pytest.raises(ValidationError):
        ClienteUpdate(email=email)


@pytest.mark.parametrize(
    "estado", ["Activo", "Inactivo", "Suspendido", "Bloqueado", "Eliminado"]
)
def test_cli06_estados_admitidos(estado):
    payload = ClienteEstadoUpdate.model_validate(
        {"estado": estado, "motivo": "Revisión"}
    )
    assert payload.estado == estado


class _EscrituraConn(_RiesgoConn):
    """Solo simula respuestas/fallos; no simula atomicidad ni triggers de SQL Server."""

    def __init__(
        self, respuestas: list[list[dict[str, Any]]], fallo: int | str | None = None
    ) -> None:
        super().__init__(respuestas)
        self.fallo = fallo

    def execute(self, statement: Any, params: dict[str, Any]) -> MagicMock:
        if len(self.consultas) == self.fallo:
            raise RuntimeError("Fallo de escritura/lectura")
        return super().execute(statement, params)

    def commit(self) -> None:
        if self.fallo == "commit":
            raise RuntimeError("Fallo de commit")
        super().commit()


def _conn_escritura(
    *,
    actual: dict[str, Any] | None = None,
    cambios: dict[str, Any] | None = None,
    lecturas: list[list[dict[str, Any]]] | None = None,
    fallo: int | str | None = None,
) -> _EscrituraConn:
    cliente = actual if actual is not None else _cliente_row()
    cambios = cambios or {"email": "nuevo@correo.ec"}
    return _EscrituraConn(
        [
            [{"id_cliente": cliente["id_cliente"], "estado": cliente["estado"]}],
            [{**cliente, "total": 1}],
            [_direccion_row(id_cliente=cliente["id_cliente"])],
            *(lecturas or []),
            [],  # UPDATE
            *[[] for _ in cambios],  # Una auditoría por cambio.
            [{**cliente, **cambios, "total": 1}],
            [_direccion_row(id_cliente=cliente["id_cliente"])],
        ],
        fallo=fallo,
    )


def _auditorias(db: _RiesgoConn) -> list[dict[str, Any]]:
    filas = [
        params
        for sql, params in db.consultas
        if "INSERT INTO Clientes.ClientesHis" in sql
    ]
    for fila in filas:
        assert fila["modificado_por"] == 12
        assert fila["direccion_ip"] == "192.0.2.10"
        assert fila["tipo_operacion"] == "U"
        assert len(fila["observaciones"]) <= 500
    return filas


def _assert_sin_escrituras(db: _RiesgoConn) -> None:
    assert not any(
        "UPDATE Clientes.Cliente" in sql or "INSERT INTO" in sql
        for sql, _ in db.consultas
    )
    assert db.commits == 0


@pytest.mark.parametrize("juridico", [False, True])
def test_cli05_edicion_valida_audita_solo_cambios_efectivos(juridico):
    actual = _cliente_row()
    cambios: dict[str, Any] = {
        "telefono_celular": "0987654321",
        "nombre_comercial": "Comercial",
    }
    if juridico:
        actual.update(
            tipo_cliente="Juridico",
            razon_social="Empresa",
            apellidos=None,
            genero=None,
            estado_civil=None,
        )
        cambios["telefono_convencional"] = "022999888"
    else:
        cambios["estado_civil"] = "Casado"
    db = _conn_escritura(actual=actual, cambios=cambios)
    payload = ClienteUpdate.model_validate({**cambios, "email": actual["email"]})
    resultado = service.editar_cliente(
        cast(Connection, db), 10, payload, 12, "192.0.2.10"
    )
    assert isinstance(resultado, service.Cliente)
    assert resultado.telefono_celular == cambios["telefono_celular"]
    assert resultado.direcciones[0].estado == "Activo"
    assert (db.commits, db.rollbacks) == (1, 0)
    assert not db.respuestas
    assert "WITH (UPDLOCK, HOLDLOCK)" in db.consultas[0][0]
    auditorias = _auditorias(db)
    assert len(auditorias) == len(cambios)
    por_campo = {a["campo"]: a for a in auditorias}
    for campo, valor in cambios.items():
        auditoria = por_campo[repository.CAMPOS_EDICION_CLIENTE[campo]]
        assert json.loads(auditoria["observaciones"]) == {
            "v": 1,
            "valorAnterior": actual[campo],
            "valorNuevo": valor,
            "motivo": "Actualización de datos",
        }
        assert auditoria["valor_nuevo"] == service.texto_historial(valor)
        assert auditoria["valor_anterior"] == service.texto_historial(actual[campo])
        assert auditoria["id_solicitud"] is None
    sql, params = db.consultas[3]
    assert "CASE WHEN :enviado_email = 1 THEN :email ELSE Email END" in sql
    assert params["enviado_email"] is False
    assert params["enviado_telefono_celular"] is True
    assert cambios["telefono_celular"] not in sql


def test_cli05_null_explicito_se_distingue_de_omision_en_sql():
    cambios = {"telefono_convencional": None}
    db = _conn_escritura(cambios=cambios)
    service.editar_cliente(
        cast(Connection, db),
        10,
        ClienteUpdate.model_validate(cambios),
        12,
        "192.0.2.10",
    )
    sql, params = db.consultas[3]
    assert "CASE WHEN :enviado_telefono_convencional = 1" in sql
    assert params["enviado_telefono_convencional"] is True
    assert params["telefono_convencional"] is None
    assert params["enviado_email"] is False
    assert json.loads(_auditorias(db)[0]["observaciones"])["valorNuevo"] is None


def test_cli05_permite_borrar_actividad_economica_sin_consultar_catalogo():
    db = _conn_escritura(cambios={"id_actividad_economica": None})
    resultado = service.editar_cliente(
        cast(Connection, db),
        10,
        ClienteUpdate(id_actividad_economica=None),
        12,
        "192.0.2.10",
    )
    assert isinstance(resultado, service.Cliente)
    assert resultado.id_actividad_economica is None
    assert not any("Catalogo.ActividadEconomica" in sql for sql, _ in db.consultas)
    assert json.loads(_auditorias(db)[0]["observaciones"])["valorNuevo"] is None


@pytest.mark.parametrize("enviados", [{}, {"email": "maria.lopez@correo.ec"}])
def test_cli05_sin_cambios_libera_bloqueo_y_no_escribe(enviados):
    actual = _cliente_row(email="maria.lopez@correo.ec")
    db = _EscrituraConn(
        [[{"id_cliente": 10, "estado": "Activo"}], [{**actual, "total": 1}], []]
    )
    resultado = service.editar_cliente(
        cast(Connection, db),
        10,
        ClienteUpdate.model_validate(enviados),
        12,
        "192.0.2.10",
    )
    assert isinstance(resultado, service.Cliente)
    assert resultado.email == actual["email"]
    _assert_sin_escrituras(db)
    assert db.rollbacks == 1


@pytest.mark.parametrize(
    ("cliente", "code", "status"),
    [
        (None, "CLIENTE_NO_ENCONTRADO", 404),
        (_cliente_row(estado="Eliminado"), "CLIENTE_NO_EDITABLE", 409),
        (_cliente_row(estado="Bloqueado"), "CLIENTE_BLOQUEADO", 423),
    ],
)
def test_cli05_cliente_inexistente_o_eliminado(cliente, code, status):
    db = _conn_escritura(actual=cliente) if cliente else _EscrituraConn([[]])
    with pytest.raises(service.HTTPException) as exc:
        service.editar_cliente(
            cast(Connection, db),
            10,
            ClienteUpdate(email="nuevo@correo.ec"),
            12,
            "192.0.2.10",
        )
    _assert_http_error(exc, status, code)
    _assert_sin_escrituras(db)
    assert db.rollbacks == 1


@pytest.mark.parametrize(
    ("tipo", "cambios"),
    [
        # Nombres y razón social son sensibles: se validan al solicitar (aprobacion.py).
        ("Natural", {"estado_civil": None}),
        ("Juridico", {"estado_civil": "Casado"}),
    ],
)
def test_cli05_valida_persona_con_estado_final(tipo, cambios):
    actual = _cliente_row()
    if tipo == "Juridico":
        actual.update(
            tipo_cliente=tipo,
            razon_social="Empresa",
            apellidos=None,
            genero=None,
            estado_civil=None,
        )
    db = _conn_escritura(actual=actual)
    with pytest.raises(service.HTTPException) as exc:
        service.editar_cliente(
            cast(Connection, db),
            10,
            ClienteUpdate.model_validate(cambios),
            12,
            "192.0.2.10",
        )
    _assert_http_error(exc, 422, "TIPO_PERSONA_INVALIDO")
    _assert_sin_escrituras(db)
    assert db.rollbacks == 1


@pytest.mark.parametrize("existe", [False, True])
def test_cli05_valida_actividad_economica(existe, monkeypatch):
    fecha = date(2026, 12, 28)
    monkeypatch.setattr(repository, "hoy", lambda: fecha)
    db = _conn_escritura(
        cambios={"id_actividad_economica": 23},
        lecturas=[[{"existe": 1}] if existe else []],
    )
    payload = ClienteUpdate(id_actividad_economica=23)
    if existe:
        resultado = service.editar_cliente(
            cast(Connection, db), 10, payload, 12, "192.0.2.10"
        )
        assert isinstance(resultado, service.Cliente)
        assert resultado.id_actividad_economica == 23
        assert json.loads(_auditorias(db)[0]["observaciones"])["valorNuevo"] == 23
    else:
        with pytest.raises(service.HTTPException) as exc:
            service.editar_cliente(cast(Connection, db), 10, payload, 12, "192.0.2.10")
        _assert_http_error(exc, 422, "CATALOGO_INVALIDO")
        _assert_sin_escrituras(db)
        assert db.rollbacks == 1
    assert db.consultas[3][1] == {"id_actividad": 23, "fecha": fecha}


@pytest.mark.parametrize("fallo", [0, 1, 2, 3, 4, 5, 6, "commit"])
def test_cli05_rollback_en_lecturas_actualizacion_auditoria_y_commit(fallo):
    db = _conn_escritura(cambios={"telefono_celular": "0987654321"}, fallo=fallo)
    with pytest.raises(RuntimeError, match="Fallo"):
        service.editar_cliente(
            cast(Connection, db),
            10,
            ClienteUpdate(telefono_celular="0987654321"),
            12,
            "192.0.2.10",
        )
    assert (db.commits, db.rollbacks) == (0, 1)


def test_cli05_fallo_segunda_auditoria_revierte_todo():
    cambios = {"telefono_celular": "0987654321", "nombre_comercial": "Nuevo Nombre"}
    db = _conn_escritura(cambios=cambios, fallo=5)
    with pytest.raises(RuntimeError):
        service.editar_cliente(
            cast(Connection, db),
            10,
            ClienteUpdate.model_validate(cambios),
            12,
            "192.0.2.10",
        )
    assert len(_auditorias(db)) == 1
    assert (db.commits, db.rollbacks) == (0, 1)


def test_cli05_prevalida_todas_las_auditorias_antes_de_escribir():
    actual = _cliente_row(nombre_comercial="x" * 250)
    db = _conn_escritura(actual=actual)
    with pytest.raises(service.HTTPException) as exc:
        service.editar_cliente(
            cast(Connection, db),
            10,
            ClienteUpdate(telefono_celular="0987654321", nombre_comercial="y" * 250),
            12,
            "192.0.2.10",
        )
    _assert_http_error(exc, 422, "AUDITORIA_EXCEDE_LIMITE")
    _assert_sin_escrituras(db)


ESTADOS_C04 = [
    "Pendiente",
    "Activo",
    "Inactivo",
    "Suspendido",
    "Bloqueado",
    "Eliminado",
]
DESTINOS_C04 = ["Activo", "Inactivo", "Suspendido", "Bloqueado", "Eliminado"]
TRANSICIONES_C04 = {
    ("Activo", "Inactivo"),
    ("Inactivo", "Activo"),
    ("Activo", "Suspendido"),
    ("Suspendido", "Activo"),
    ("Activo", "Bloqueado"),
    ("Bloqueado", "Activo"),
    *[(estado, "Eliminado") for estado in ESTADOS_C04 if estado != "Eliminado"],
}


@pytest.mark.parametrize("origen", ESTADOS_C04)
@pytest.mark.parametrize("destino", DESTINOS_C04)
def test_cli06_matriz_de_transiciones(origen, destino):
    lecturas = [[], []] if destino in ("Inactivo", "Eliminado") else []
    db = _conn_escritura(
        actual=_cliente_row(estado=origen),
        cambios={"estado": destino},
        lecturas=lecturas,
    )
    payload = ClienteEstadoUpdate.model_validate(
        {"estado": destino, "motivo": "Revisión"}
    )
    requiere_aprobacion = (
        destino == "Bloqueado"
        or (destino == "Activo" and origen == "Bloqueado")
        or destino == "Eliminado"
    )
    if (origen, destino) in TRANSICIONES_C04:
        solicitar = (
            MagicMock(return_value=SolicitudAceptada(id_solicitud=1))
            if requiere_aprobacion
            else None
        )
        resultado = service.cambiar_estado_cliente(
            cast(Connection, db),
            10,
            payload,
            12,
            "192.0.2.10",
            ("ASESOR",),
            solicitar=solicitar,
        )
        if requiere_aprobacion:
            assert isinstance(resultado, SolicitudAceptada)
            assert (db.commits, db.rollbacks) == (0, 1)
        else:
            assert isinstance(resultado, service.Cliente)
            assert resultado.estado == destino
            assert resultado.direcciones[0].estado == "Activo"
            auditoria = _auditorias(db)
            assert len(auditoria) == 1
            assert auditoria[0]["campo"] == "Estado"
            assert json.loads(auditoria[0]["observaciones"]) == {
                "v": 1,
                "valorAnterior": origen,
                "valorNuevo": destino,
                "motivo": "Revisión",
            }
            assert (db.commits, db.rollbacks) == (1, 0)
            assert not db.respuestas
    else:
        with pytest.raises(service.HTTPException) as exc:
            service.cambiar_estado_cliente(
                cast(Connection, db), 10, payload, 12, "192.0.2.10", ("ASESOR",)
            )
        _assert_http_error(exc, 409, "TRANSICION_INVALIDA")
        _assert_sin_escrituras(db)
        assert db.rollbacks == 1


@pytest.mark.parametrize("rol", ["ASESOR", "SUPERVISOR", "ADMIN"])
@pytest.mark.parametrize(
    ("origen", "destino"), [("Activo", "Bloqueado"), ("Bloqueado", "Activo")]
)
def test_cli06_bloqueo_desbloqueo_para_roles_confirmados(rol, origen, destino):
    db = _conn_escritura(
        actual=_cliente_row(estado=origen), cambios={"estado": destino}
    )
    payload = ClienteEstadoUpdate.model_validate(
        {"estado": destino, "motivo": "Control"}
    )
    solicitar = MagicMock(return_value=SolicitudAceptada(id_solicitud=1))
    assert isinstance(
        service.cambiar_estado_cliente(
            cast(Connection, db),
            10,
            payload,
            12,
            "192.0.2.10",
            (rol,),
            solicitar=solicitar,
        ),
        SolicitudAceptada,
    )


@pytest.mark.parametrize("roles", [(), ("AUDITOR",), ("CAJERO",)])
def test_cli06_rechaza_roles_no_autorizados_sin_consultar(roles):
    db = _EscrituraConn([])
    with pytest.raises(service.HTTPException) as exc:
        service.cambiar_estado_cliente(
            cast(Connection, db),
            10,
            ClienteEstadoUpdate(estado="Bloqueado", motivo="Control"),
            12,
            "192.0.2.10",
            roles,
        )
    _assert_http_error(exc, 403, "SIN_PERMISO")
    assert db.consultas == []


def test_cli06_cliente_inexistente():
    db = _EscrituraConn([[]])
    with pytest.raises(service.HTTPException) as exc:
        service.cambiar_estado_cliente(
            cast(Connection, db),
            999,
            ClienteEstadoUpdate(estado="Activo", motivo="Control"),
            12,
            "192.0.2.10",
            ("ASESOR",),
        )
    _assert_http_error(exc, 404, "CLIENTE_NO_ENCONTRADO")
    assert db.rollbacks == 1


def test_cli06_rechaza_motivo_que_no_cabe_en_json_sin_truncarlo():
    db = _conn_escritura(cambios={"estado": "Suspendido"})
    payload = ClienteEstadoUpdate.model_construct(estado="Suspendido", motivo="x" * 500)
    with pytest.raises(service.HTTPException) as exc:
        service.cambiar_estado_cliente(
            cast(Connection, db), 10, payload, 12, "192.0.2.10", ("ASESOR",)
        )
    _assert_http_error(exc, 422, "AUDITORIA_EXCEDE_LIMITE")
    _assert_sin_escrituras(db)
    assert db.rollbacks == 1


@pytest.mark.parametrize("destino", ["Inactivo", "Eliminado"])
@pytest.mark.parametrize(
    ("estado", "saldo", "retenido"),
    [
        ("Activa", "0", "0"),
        ("Bloqueada", "0", "0"),
        ("Inactiva", "1.01", "0"),
        ("Cerrada", "0", "0.01"),
    ],
)
def test_cli06_cuentas_que_impiden_baja(destino, estado, saldo, retenido):
    cuentas = [
        {"estado": estado, "saldo": Decimal(saldo), "saldo_retenido": Decimal(retenido)}
    ]
    db = _conn_escritura(cambios={"estado": destino}, lecturas=[cuentas])
    with pytest.raises(service.HTTPException) as exc:
        service.cambiar_estado_cliente(
            cast(Connection, db),
            10,
            ClienteEstadoUpdate.model_validate({"estado": destino, "motivo": "Baja"}),
            12,
            "192.0.2.10",
            ("ADMIN",),
        )
    _assert_http_error(exc, 409, "CLIENTE_CON_PRODUCTOS")
    _assert_sin_escrituras(db)
    assert db.rollbacks == 1
    assert "WITH (UPDLOCK, HOLDLOCK)" in db.consultas[3][0]
    assert db.consultas[3][1] == {"id_cliente": 10}


def _cuota_estado_row(**overrides: Any) -> dict[str, Any]:
    return {
        "id_plan_cuota": 50,
        "id_cuota": 60,
        "numero": 1,
        "version": 1,
        "estado": "PENDIENTE",
        "capital_pendiente": Decimal(100),
        "interes": Decimal(10),
        "seguros": Decimal(2),
        "impuestos": Decimal(1),
        "capital_pagado": None,
        "interes_pagado": None,
        "seguros_pagados": None,
        "impuestos_pagados": None,
        "mora_pendiente": Decimal(0),
        **overrides,
    }


def _cuota_pagada(**overrides: Any) -> dict[str, Any]:
    return _cuota_estado_row(
        **{
            "estado": "PAGADA",
            "capital_pagado": Decimal(100),
            "interes_pagado": Decimal(10),
            "seguros_pagados": Decimal(2),
            "impuestos_pagados": Decimal(1),
            **overrides,
        },
    )


def _lecturas_credito(
    cuotas: list[dict[str, Any]], resumenes: list[dict[str, Any]] | None = None
) -> list[list[dict[str, Any]]]:
    return [
        [],
        [{"id_solicitud": 30, "estado": "DESEMBOLSADO"}],
        resumenes
        if resumenes is not None
        else [{"version": 1, "numero_total_cuotas": 1}],
        cuotas,
    ]


@pytest.mark.parametrize(
    "cuota",
    [
        _cuota_estado_row(),
        _cuota_estado_row(estado="VENCIDA"),
        _cuota_estado_row(capital_pendiente=Decimal(0)),
        _cuota_pagada(mora_pendiente=Decimal("0.01")),
    ],
)
def test_cli06_credito_con_deuda_real_impide_baja(cuota):
    db = _conn_escritura(
        cambios={"estado": "Inactivo"}, lecturas=_lecturas_credito([cuota])
    )
    with pytest.raises(service.HTTPException) as exc:
        service.cambiar_estado_cliente(
            cast(Connection, db),
            10,
            ClienteEstadoUpdate(estado="Inactivo", motivo="Baja"),
            12,
            "192.0.2.10",
            ("ADMIN",),
        )
    _assert_http_error(exc, 409, "CLIENTE_CON_PRODUCTOS")
    _assert_sin_escrituras(db)
    assert db.rollbacks == 1
    sql = db.consultas[6][0]
    for tabla in (
        "CreditoPlanAmortizacion",
        "CreditoCuota",
        "CreditoCuotaPago",
        "CreditoCuotaMora",
    ):
        assert tabla in sql
    assert "CapitalOriginal - c.CapitalAbonado" in sql
    assert "mora.Liquidada = 0" in sql
    assert "WITH (UPDLOCK, HOLDLOCK)" in sql
    assert db.consultas[6][1] == {"id_solicitud": 30}
    assert not any("CreditoSolicitud" in sql for sql, _ in db.consultas)


def test_cli06_credito_totalmente_pagado_no_impide_baja():
    db = _conn_escritura(
        cambios={"estado": "Inactivo"}, lecturas=_lecturas_credito([_cuota_pagada()])
    )
    resultado = service.cambiar_estado_cliente(
        cast(Connection, db),
        10,
        ClienteEstadoUpdate(estado="Inactivo", motivo="Baja"),
        12,
        "192.0.2.10",
        ("ADMIN",),
    )
    assert resultado.estado == "Inactivo"
    assert (db.commits, db.rollbacks) == (1, 0)
    assert not db.respuestas


@pytest.mark.parametrize("estado_desembolso", ["REVERSADO"])
def test_cli06_sin_productos_vigentes_permite_baja(estado_desembolso):
    lecturas = [
        [{"estado": "Inactiva", "saldo": Decimal(0), "saldo_retenido": Decimal(0)}],
        [{"id_solicitud": 30, "estado": estado_desembolso}],
    ]
    db = _conn_escritura(cambios={"estado": "Eliminado"}, lecturas=lecturas)
    solicitar = MagicMock(return_value=SolicitudAceptada(id_solicitud=1))
    resultado = service.cambiar_estado_cliente(
        cast(Connection, db),
        10,
        ClienteEstadoUpdate(estado="Eliminado", motivo="Baja"),
        12,
        "192.0.2.10",
        ("ADMIN",),
        solicitar=solicitar,
    )
    assert isinstance(resultado, SolicitudAceptada)
    # E5-07: eliminar espera la aprobación; nada se escribe antes.
    _assert_sin_escrituras(db)
    assert db.rollbacks == 1


@pytest.mark.parametrize(
    ("resumenes", "cuotas"),
    [
        ([], []),
        ([{"version": 1, "numero_total_cuotas": 1}], []),
        ([{"version": 1, "numero_total_cuotas": 2}], [_cuota_pagada()]),
        ([{"version": 2, "numero_total_cuotas": 1}], [_cuota_pagada()]),
        ([{"version": 1, "numero_total_cuotas": 1}], [_cuota_pagada(id_cuota=None)]),
        (
            [{"version": 1, "numero_total_cuotas": 1}],
            [_cuota_pagada(capital_pagado=None)],
        ),
        (
            [{"version": 1, "numero_total_cuotas": 1}],
            [_cuota_pagada(capital_pagado=Decimal(99))],
        ),
        (
            [{"version": 1, "numero_total_cuotas": 1}],
            [_cuota_estado_row(estado="DESCONOCIDO")],
        ),
        (
            [{"version": 1, "numero_total_cuotas": 1}],
            [_cuota_estado_row(capital_pendiente="desconocido")],
        ),
    ],
)
def test_cli06_deuda_incierta_se_rechaza_sin_escribir(resumenes, cuotas):
    db = _conn_escritura(
        cambios={"estado": "Inactivo"}, lecturas=_lecturas_credito(cuotas, resumenes)
    )
    with pytest.raises(service.HTTPException) as exc:
        service.cambiar_estado_cliente(
            cast(Connection, db),
            10,
            ClienteEstadoUpdate(estado="Inactivo", motivo="Baja"),
            12,
            "192.0.2.10",
            ("ADMIN",),
        )
    _assert_http_error(exc, 503, "DEUDA_CLIENTE_NO_VERIFICABLE")
    _assert_sin_escrituras(db)
    assert db.rollbacks == 1


@pytest.mark.parametrize("fallo", [0, 1, 2, 3, 4, 5, 6, "commit"])
def test_cli06_rollback_en_todas_las_etapas_de_escritura(fallo):
    db = _conn_escritura(cambios={"estado": "Suspendido"}, fallo=fallo)
    with pytest.raises(RuntimeError, match="Fallo"):
        service.cambiar_estado_cliente(
            cast(Connection, db),
            10,
            ClienteEstadoUpdate(estado="Suspendido", motivo="Control"),
            12,
            "192.0.2.10",
            ("ASESOR",),
        )
    assert (db.commits, db.rollbacks) == (0, 1)


@pytest.mark.parametrize("fallo", [3, 4, 5, 6])
def test_cli06_rollback_si_falla_lectura_de_productos(fallo):
    db = _conn_escritura(
        cambios={"estado": "Inactivo"},
        lecturas=_lecturas_credito([_cuota_pagada()]),
        fallo=fallo,
    )
    with pytest.raises(RuntimeError, match="Fallo"):
        service.cambiar_estado_cliente(
            cast(Connection, db),
            10,
            ClienteEstadoUpdate(estado="Inactivo", motivo="Baja"),
            12,
            "192.0.2.10",
            ("ADMIN",),
        )
    _assert_sin_escrituras(db)
    assert db.rollbacks == 1


def test_auditoria_json_tiene_limite_exacto_y_no_trunca():
    base = repository.observaciones_cambio(None, None, "")
    motivo = "x" * (500 - len(base))
    valor = repository.observaciones_cambio(None, None, motivo)
    assert len(valor.encode("ascii")) == 500
    assert json.loads(valor)["motivo"] == motivo
    with pytest.raises(service.HTTPException) as exc:
        repository.observaciones_cambio(None, None, motivo + "x")
    _assert_http_error(exc, 422, "AUDITORIA_EXCEDE_LIMITE")


@pytest.mark.parametrize("anterior", ["anterior@correo.ec", None, 23, "María Ñ. ' --"])
def test_cli07_recupera_valor_anterior_de_json_versionado(anterior):
    observaciones = repository.observaciones_cambio(anterior, "nuevo", "Motivo")
    db = _RiesgoConn(
        [
            [{"id_cliente": 10, "estado": "Activo"}],
            [
                _historial_row(
                    observaciones=observaciones,
                    fecha_modificacion=datetime(2026, 11, 4, 15),
                )
            ],
        ]
    )
    resultado = service.listar_historial_cliente(cast(Connection, db), 10)
    assert resultado.items[0].valor_anterior == (
        None if anterior is None else str(anterior)
    )
    assert resultado.items[0].fecha_modificacion.tzinfo == UTC
    assert json.loads(resultado.items[0].observaciones)["valorNuevo"] == "nuevo"
    _assert_solo_lectura(db)


@pytest.mark.parametrize(
    "observaciones",
    [
        "Texto legado",
        "{json inválido",
        "[]",
        '{"v":2,"valorAnterior":"x"}',
        '{"v":1,"valorAnterior":{"x":1},"valorNuevo":"x","motivo":"m"}',
    ],
)
def test_cli07_no_inventa_valores_para_legado(observaciones):
    db = _RiesgoConn(
        [
            [{"id_cliente": 10, "estado": "Activo"}],
            [_historial_row(observaciones=observaciones)],
        ]
    )
    assert (
        service.listar_historial_cliente(cast(Connection, db), 10)
        .items[0]
        .valor_anterior
        is None
    )
    _assert_solo_lectura(db)


def test_vinculo_de_auditoria_usa_el_id_interno():
    usuario = replace(_usuario_historial("ADMIN"), id_interno=12)
    assert auth.id_usuario_auditoria(usuario) == 12


def test_usuario_sin_vinculo_no_recibe_id_fijo():
    with pytest.raises(service.HTTPException) as exc:
        auth.id_usuario_auditoria(_usuario_historial("ADMIN"))
    _assert_http_error(exc, 403, "USUARIO_SIN_VINCULO_AUDITORIA")


@pytest.mark.parametrize("estado", [False, True])
def test_routers_edicion_propagan_identidad_roles_e_ip_confiable(monkeypatch, estado):
    from starlette.requests import Request

    conn = _fake_conn()
    usuario = _usuario_historial("ASESOR")
    esperado = service.Cliente(**_cliente_row(direcciones=[]))
    metodo = MagicMock(return_value=esperado)
    request = Request(
        {
            "type": "http",
            "client": ("192.0.2.10", 1234),
            "headers": [(b"x-forwarded-for", b"203.0.113.99")],
        }
    )
    if estado:
        monkeypatch.setattr(service, "cambiar_estado_cliente", metodo)
        payload = ClienteEstadoUpdate(estado="Bloqueado", motivo="Control")
        resultado_estado = router.cambiar_estado_cliente(
            10, payload, request, Response(), usuario, 12, conn
        )
        assert isinstance(resultado_estado, service.Cliente)
        assert resultado_estado.identificacion == "******4065"
        metodo.assert_called_once()
        args = metodo.call_args.args
        kwargs = metodo.call_args.kwargs
        assert args == (conn, 10, payload, 12, "192.0.2.10", ("ASESOR",))
        assert callable(kwargs.get("solicitar"))
    else:
        monkeypatch.setattr(service, "editar_cliente", metodo)
        payload_edicion = ClienteUpdate(telefono_celular="0987654321")
        resultado = router.editar_cliente(
            10, payload_edicion, request, Response(), usuario, 12, conn
        )
        assert isinstance(resultado, service.Cliente)
        assert resultado.identificacion == "******4065"
        args = metodo.call_args.args
        assert args[:5] == (conn, 10, payload_edicion, 12, "192.0.2.10")
        assert callable(args[5])


def test_cli05_cli06_openapi_sin_sockets():
    contrato = app.openapi()
    for sufijo, operacion, modelo, roles in [
        ("", "CLI05", "ClienteUpdate", ["ASESOR", "ADMIN"]),
        ("/estado", "CLI06", "ClienteEstadoUpdate", ["ASESOR", "SUPERVISOR", "ADMIN"]),
    ]:
        ruta = contrato["paths"][f"/api/v1/clientes/{{idCliente}}{sufijo}"]["patch"]
        assert ruta["operationId"] == operacion
        assert ruta["x-roles"] == roles
        assert ruta["security"] == [{"APIKeyCookie": []}]
        assert ruta["requestBody"]["content"]["application/json"]["schema"][
            "$ref"
        ].endswith("/" + modelo)
        assert {p["name"] for p in ruta["parameters"]} == {"idCliente"}
        for status in ("400", "401", "403", "404", "409", "422", "503"):
            assert "application/problem+json" in ruta["responses"][status]["content"]
    edicion = contrato["paths"]["/api/v1/clientes/{idCliente}"]["patch"]["responses"]
    assert edicion["202"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/SolicitudAceptada"
    )
    assert "application/problem+json" in edicion["423"]["content"]
    modelo = contrato["components"]["schemas"]["ClienteUpdate"]
    assert modelo["additionalProperties"] is False
    assert not {"estado", "tipoCliente", "genero"} & modelo["properties"].keys()
    assert {"identificacion", "tipoDocumento", "fechaNacimiento"} <= modelo[
        "properties"
    ].keys()
    assert modelo["properties"]["nombres"]["type"] == "string"
    assert modelo["properties"]["email"]["type"] == "string"
    assert modelo["properties"]["telefonoCelular"]["type"] == "string"


@pytest.mark.parametrize("destino", ["Inactivo", "Eliminado"])
def test_cli06_obligacion_de_desembolso_pendiente_impide_baja(destino):
    db = _conn_escritura(
        cambios={"estado": destino},
        lecturas=[
            [{"estado": "Inactiva", "saldo": Decimal(0), "saldo_retenido": Decimal(0)}],
            [{"id_solicitud": 30, "estado": "PENDIENTE"}],
        ],
    )
    with pytest.raises(service.HTTPException) as exc:
        service.cambiar_estado_cliente(
            cast(Connection, db),
            10,
            ClienteEstadoUpdate.model_validate({"estado": destino, "motivo": "Baja"}),
            12,
            "192.0.2.10",
            ("ADMIN",),
        )
    _assert_http_error(exc, 409, "CLIENTE_CON_PRODUCTOS")
    _assert_sin_escrituras(db)
    assert db.rollbacks == 1


@pytest.mark.parametrize(
    "estado,principal,enviados,code",
    [
        ("Eliminado", False, {"esPrincipal": True}, "DIRECCION_NO_EDITABLE"),
        ("Eliminado", False, {"sector": "Otro"}, "DIRECCION_NO_EDITABLE"),
        ("Inactivo", False, {"esPrincipal": True}, "DIRECCION_NO_ACTIVA"),
        ("Activo", True, {"esPrincipal": False}, "DIRECCION_PRINCIPAL_REQUERIDA"),
    ],
)
def test_cli11_preserva_principal_activa(estado, principal, enviados, code):
    db = _RiesgoConn(
        [
            [{"id_cliente": 10, "estado": "Activo"}],
            [_direccion_row(estado=estado, es_principal=principal)],
        ]
    )
    with pytest.raises(service.HTTPException) as exc:
        service.editar_direccion(
            cast(Connection, db),
            10,
            1,
            service.DireccionUpdate.model_validate(enviados),
            12,
            "192.0.2.10",
        )
    _assert_http_error(exc, 409, code)
    assert not any("UPDATE " in sql for sql, _ in db.consultas)
    assert "UPDLOCK, HOLDLOCK" in db.consultas[0][0]
    assert db.rollbacks == 1 and db.commits == 0


def test_cli11_patch_no_reescribe_campos_omitidos_con_snapshot_antiguo():
    anterior = _direccion_row(sector="Anterior")
    # Otro escritor ya guardó este sector después del snapshot de la llamada.
    persistida = {
        **anterior,
        "sector": "Cambio concurrente",
        "calle_direccion": "Calle nueva",
    }
    db = _RiesgoConn([[persistida], []])
    resultado = repository.actualizar_direccion(
        cast(Connection, db),
        10,
        1,
        {"calle_direccion": "Calle nueva"},
        modificado_por=12,
        direccion_ip="192.0.2.10",
        valores_anteriores=anterior,
    )
    sql, params = db.consultas[0]
    assert "ELSE Sector END" in sql and "ELSE EsPrincipal END" in sql
    assert params["enviado_calle_direccion"] is True
    assert params["calle_direccion"] == "Calle nueva"
    assert params["enviado_sector"] is False and params["sector"] is None
    assert params["enviado_es_principal"] is False
    assert resultado["sector"] == "Cambio concurrente"


@pytest.mark.parametrize("operacion", ["alta", "edicion", "baja"])
def test_direcciones_bloquean_cliente_antes_de_consultar_y_escribir(
    monkeypatch, operacion
):
    db = _RiesgoConn([[{"id_cliente": 10, "estado": "Activo"}]])

    def fallar(*args, **kwargs):
        raise RuntimeError("lectura interrumpida")

    metodo = {
        "alta": "existe_ciudad",
        "edicion": "obtener_direccion",
        "baja": "obtener_direccion",
    }[operacion]
    monkeypatch.setattr(repository, metodo, fallar)
    with pytest.raises(RuntimeError):
        if operacion == "alta":
            service.agregar_direccion(
                cast(Connection, db), 10, _payload_direccion_nueva(), 12, "192.0.2.10"
            )
        elif operacion == "edicion":
            service.editar_direccion(
                cast(Connection, db),
                10,
                1,
                service.DireccionUpdate(sector="Otro"),
                12,
                "192.0.2.10",
            )
        else:
            service.eliminar_direccion(cast(Connection, db), 10, 1, 12, "192.0.2.10")
    assert "Clientes.Cliente WITH (UPDLOCK, HOLDLOCK)" in db.consultas[0][0]
    assert db.rollbacks == 1 and db.commits == 0


@pytest.mark.parametrize(
    "campo,valor",
    [
        ("email", "no-es-email"),
        ("nombres", "   "),
        ("nombres", "A" * 251),
        ("apellidos", "   "),
        ("razon_social", "A" * 251),
        ("nombre_comercial", "A" * 251),
    ],
)
def test_alta_y_edicion_comparten_validaciones_de_cliente(campo, valor):
    with pytest.raises(ValidationError):
        ClienteCreate.model_validate(
            _payload_natural_valido().model_dump() | {campo: valor}
        )
    with pytest.raises(ValidationError):
        ClienteUpdate.model_validate({campo: valor})


@pytest.mark.parametrize(
    "campo,valor",
    [
        ("sector", "A" * 51),
        ("calle_direccion", "A" * 251),
        ("referencia_ubicacion", "   "),
        ("codigo_postal", "ABC123"),
    ],
)
def test_direcciones_validan_longitudes_y_formatos_en_todas_las_escrituras(
    campo, valor
):
    base = _payload_natural_valido().direccion.model_dump()
    for modelo in (DireccionCreate, service.DireccionNueva, service.DireccionUpdate):
        with pytest.raises(ValidationError):
            modelo.model_validate(base | {campo: valor})


@pytest.mark.parametrize(
    "campo",
    [
        "tipoDireccion",
        "codigoPais",
        "idCiudad",
        "calleDireccion",
        "referenciaUbicacion",
        "esPrincipal",
    ],
)
def test_cli11_null_no_borra_columnas_obligatorias(campo):
    with pytest.raises(ValidationError):
        service.DireccionUpdate.model_validate({campo: None})
    assert service.DireccionUpdate.model_validate({"sector": None}).sector is None


def test_cli02_siempre_registra_una_direccion_principal():
    with pytest.raises(ValidationError):
        DireccionCreate.model_validate(
            {
                "idCiudad": 1,
                "calleDireccion": "Calle",
                "referenciaUbicacion": "Parque",
                "esPrincipal": False,
            }
        )


@pytest.mark.parametrize("ruc", ["1790085783001", "1799999999001", "1760000000001"])
def test_ruc_sociedades_no_se_valida_como_cedula_natural(ruc):
    valida, mensaje = service.validar_ruc(ruc)
    assert valida and "SRI" in mensaje


@pytest.mark.parametrize(
    "documento,tipo", [("١٧١٠٠٣٤٠٦٥", "C"), ("ABCDé", "P"), ("2591234567001", "R")]
)
def test_documentos_rechazan_caracteres_fuera_del_formato_sql(documento, tipo):
    assert service.validar_formato_documento(tipo, documento)[0] is False


@pytest.mark.parametrize("estado", ["Activa", "Inactiva", "Bloqueada", "Cerrada"])
def test_perfil_cuenta_publica_los_mismos_estados_que_cuentas(estado):
    fila = _perfil_mock()["cuentas"][0] | {"estado": estado, "id_moneda": 840}
    cuenta = service.CuentaPerfil(**fila)
    assert cuenta.model_dump(by_alias=True)["estado"] == estado.upper()


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("POST", "/api/v1/clientes", {}),
        ("PATCH", "/api/v1/clientes/10", {"email": "invalido"}),
        ("POST", "/api/v1/clientes/10/direcciones", {}),
        ("PATCH", "/api/v1/clientes/10/direcciones/1", {"calleDireccion": None}),
        ("GET", "/api/v1/clientes/validar-identificacion", None),
    ],
)
def test_errores_de_validacion_clientes_tienen_un_solo_formato(method, path, body):
    import asyncio

    import httpx
    from fastapi import FastAPI

    from app.core.database.db import cooperativa
    from tests.sesion import simular_sesion

    local = FastAPI()
    local.include_router(router.router, prefix="/api/v1")
    simular_sesion(local)
    local.dependency_overrides[cooperativa] = lambda: None

    async def llamar():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=local), base_url="http://test"
        ) as client:
            return await client.request(method, path, json=body)

    respuesta = asyncio.run(llamar())
    assert respuesta.status_code == 400
    assert respuesta.headers["content-type"] == "application/problem+json"
    assert respuesta.json()["code"] == "DATOS_INVALIDOS"
    assert respuesta.json()["traceId"] and respuesta.json()["errors"]
    assert all("input" not in error for error in respuesta.json()["errors"])


def test_error_sql_en_direcciones_se_traduce_sin_exponer_parametros(monkeypatch):
    import asyncio

    import httpx
    from fastapi import FastAPI
    from sqlalchemy.exc import DBAPIError

    from app.core.database.db import cooperativa
    from tests.sesion import simular_sesion

    local = FastAPI()
    local.include_router(router.router, prefix="/api/v1")
    simular_sesion(local)
    local.dependency_overrides[cooperativa] = lambda: None

    def fallar(*args):
        raise DBAPIError(
            "SELECT DATO_PRIVADO",
            {"identificacion": "DATO_PRIVADO"},
            Exception("error simulado"),
            False,
        )

    monkeypatch.setattr(service, "listar_direcciones", fallar)

    async def llamar():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=local), base_url="http://test"
        ) as client:
            return await client.get("/api/v1/clientes/10/direcciones")

    respuesta = asyncio.run(llamar())
    assert respuesta.status_code == 500
    assert respuesta.headers["content-type"] == "application/problem+json"
    assert respuesta.json()["code"] == "ERROR_INTERNO"
    assert "DATO_PRIVADO" not in respuesta.text


@pytest.mark.parametrize("estado", ["Activo", "Inactivo"])
def test_cli12_baja_registra_usuario_ip_fecha_y_transicion(estado):
    db = _RiesgoConn(
        [
            [{"id_cliente": 10, "estado": "Activo"}],
            [_direccion_row(id_direccion=5, es_principal=False, estado=estado)],
            [],
            [],
        ]
    )
    service.eliminar_direccion(cast(Connection, db), 10, 5, 12, "192.0.2.10")
    assert db.commits == 1 and db.rollbacks == 0 and not db.respuestas
    sql, params = db.consultas[2]
    assert "UPDATE Clientes.Direcciones" in sql
    assert params == {"id_cliente": 10, "id_direccion": 5}
    sql, params = db.consultas[3]
    assert "INSERT INTO Clientes.ClientesHis" in sql
    assert params["tipo_operacion"] == "D" and params["campo"] == "DIRECCION.estado"
    assert params["modificado_por"] == 12 and params["direccion_ip"] == "192.0.2.10"
    assert params["fecha_modificacion"].tzinfo is UTC
    datos = json.loads(params["observaciones"])
    assert datos["valorAnterior"] == estado and datos["valorNuevo"] == "Eliminado"
    assert datos["motivo"] == "Baja lógica de dirección 5"


def test_cli12_reintento_de_baja_no_inventa_otro_cambio_ni_historial():
    db = _RiesgoConn(
        [
            [{"id_cliente": 10, "estado": "Activo"}],
            [_direccion_row(id_direccion=5, es_principal=False, estado="Eliminado")],
        ]
    )
    service.eliminar_direccion(cast(Connection, db), 10, 5, 12, "192.0.2.10")
    assert db.commits == 0 and db.rollbacks == 1 and not db.respuestas
    assert not any("UPDATE " in sql or "INSERT " in sql for sql, _ in db.consultas)


@pytest.mark.parametrize("fallo", [2, 3, "commit"])
def test_cli12_fallo_de_baja_historial_o_commit_revierte_ambos(fallo):
    db = _EscrituraConn(
        [
            [{"id_cliente": 10, "estado": "Activo"}],
            [_direccion_row(id_direccion=5, es_principal=False)],
            [],
            [],
        ],
        fallo=fallo,
    )
    with pytest.raises(RuntimeError):
        service.eliminar_direccion(cast(Connection, db), 10, 5, 12, "192.0.2.10")
    assert db.commits == 0 and db.rollbacks == 1


def test_cli12_http_identidad_de_sesion_y_mecanismo_ip_actual(monkeypatch):
    import asyncio

    import httpx
    from fastapi import FastAPI

    from app.core.database.db import cooperativa
    from tests.sesion import USUARIO

    local = FastAPI()
    local.include_router(router.router, prefix="/api/v1")
    local.dependency_overrides[auth.usuario_actual] = lambda: replace(
        USUARIO, id_interno=12
    )
    local.dependency_overrides[cooperativa] = lambda: None
    eliminar = MagicMock()
    monkeypatch.setattr(service, "eliminar_direccion", eliminar)

    async def llamar():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=local), base_url="http://test"
        ) as client:
            return await client.delete(
                "/api/v1/clientes/10/direcciones/5?modificadoPor=999",
                headers={"x-forwarded-for": "203.0.113.77, 192.0.2.1"},
            )

    respuesta = asyncio.run(llamar())
    assert respuesta.status_code == 204
    # ASVS 4.1.3: X-Forwarded-For del cliente se ignora; queda la IP de la conexión
    eliminar.assert_called_once_with(None, 10, 5, 12, "127.0.0.1")


def test_cli12_sin_usuario_interno_no_se_ejecuta_baja(monkeypatch):
    import asyncio

    import httpx
    from fastapi import FastAPI

    from app.core.database.db import cooperativa
    from tests.sesion import USUARIO

    local = FastAPI()
    local.include_router(router.router, prefix="/api/v1")
    local.dependency_overrides[auth.usuario_actual] = lambda: replace(
        USUARIO, id_interno=None
    )
    local.dependency_overrides[cooperativa] = lambda: None
    eliminar = MagicMock()
    monkeypatch.setattr(service, "eliminar_direccion", eliminar)

    async def llamar():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=local), base_url="http://test"
        ) as client:
            return await client.delete("/api/v1/clientes/10/direcciones/5")

    assert asyncio.run(llamar()).status_code == 403
    eliminar.assert_not_called()


def test_critico_rechaza_y_alto_va_al_supervisor():
    from app.modules.clientes.schemas import ContenidoRiesgo
    from app.modules.clientes.service import (
        calcular_evaluacion_riesgo,
        requiere_revision_supervisor,
    )

    def tipo(id_, categoria, impide=False):
        return {
            "id_tipo_antecedente": id_,
            "categoria": categoria,
            "impide_vinculacion": impide,
        }

    def revision(tipos, pep=False):
        nivel, resultado, principal = calcular_evaluacion_riesgo(tipos, pep)
        contenido = ContenidoRiesgo.model_validate(
            {
                "nivel_riesgo_laft": nivel,
                "es_pep": pep,
                "resultado_evaluacion": resultado,
                "tiene_antecedentes": bool(tipos),
                "id_tipo_antecedente": principal,
                "antecedentes": [t["id_tipo_antecedente"] for t in tipos],
                "evaluador": 1,
                "direccion_ip": "127.0.0.1",
            }
        )
        return resultado, requiere_revision_supervisor(contenido)

    # Alto: aprobado solo si el supervisor lo aprueba en la cola CLI-RIESGO
    assert calcular_evaluacion_riesgo([tipo(5, "Alto")], False) == (
        "Alto",
        "Aprobado",
        5,
    )
    assert revision([tipo(5, "Alto")]) == ("Aprobado", True)
    # Crítico: rechazado y registrado de inmediato, aunque además sea PEP
    assert revision([tipo(7, "Critico", True)]) == ("Rechazado", False)
    assert revision([tipo(7, "Critico", True)], pep=True) == ("Rechazado", False)
    assert revision([tipo(5, "Alto"), tipo(7, "Critico", True)]) == ("Rechazado", False)
    # Sin antecedentes: directo; PEP sin antecedentes: al supervisor
    assert revision([]) == ("Aprobado", False)
    assert revision([], pep=True) == ("Aprobado", True)
