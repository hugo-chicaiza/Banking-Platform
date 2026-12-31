import asyncio
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Connection
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import entidad as entidad_actual
from app.core.database.db import cooperativa
from app.core.database.entidad import Entidad
from app.core.documentos import ArchivoRechazado, Documento, Referencia, clamav
from app.core.security.audit import AccesoDenegadoMiddleware
from app.core.security.auth import Usuario, require_auth, usuario_actual
from app.main import app
from app.modules.clientes import archivos, archivos_huerfanos
from app.modules.seguridad import funciones
from tests.sesion import simular_sesion, usuario_con_roles


def _peticion(*fragmentos: bytes) -> Request:
    partes = iter(fragmentos)

    async def recibir():
        datos = next(partes, None)
        return {
            "type": "http.request",
            "body": datos or b"",
            "more_body": datos is not None,
        }

    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/clientes/1/archivos",
            "headers": [(b"content-type", b"multipart/form-data; boundary=demo")],
            "client": ("127.0.0.1", 10001),
        },
        recibir,
    )


def _cuerpo(datos: bytes) -> bytes:
    return (
        b'--demo\r\nContent-Disposition: form-data; name="claseDocumento"\r\n\r\nOTRO\r\n'
        b'--demo\r\nContent-Disposition: form-data; name="archivo"; filename="evidencia.pdf"\r\n'
        b"Content-Type: application/pdf\r\n\r\n" + datos + b"\r\n--demo--\r\n"
    )


def test_multipart_acepta_el_limite_exacto_y_mantiene_el_nombre():
    cuerpo = _cuerpo(b"x" * archivos.MAX_BYTES)
    carga = asyncio.run(
        archivos.recibir_archivo(_peticion(cuerpo[:80], cuerpo[80:]), Mock())
    )
    assert carga.clase == "OTRO"
    assert carga.nombre == "evidencia.pdf"
    assert len(carga.contenido) == archivos.MAX_BYTES


@pytest.mark.parametrize("tamano", [archivos.MAX_BYTES + 1, 6 * 1024 * 1024])
def test_multipart_rechaza_archivo_grande_sin_content_length(tamano):
    cuerpo = _cuerpo(b"x" * tamano)
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            archivos.recibir_archivo(_peticion(cuerpo[:256], cuerpo[256:]), Mock())
        )
    assert error.value.status_code == 413


def test_multipart_truncado_no_acepta_un_formulario_parcial():
    cuerpo = _cuerpo(b"archivo de prueba")[:-10]
    with pytest.raises(HTTPException) as error:
        asyncio.run(archivos.recibir_archivo(_peticion(cuerpo), Mock()))
    assert error.value.status_code == 422


@pytest.mark.parametrize(
    ("fragmentos", "espera"),
    [
        ([b"stream: ", b"OK\0"], None),
        ([b"stream: Test.Signature FOUND\0"], ArchivoRechazado),
        ([b"stream: OK"], clamav.AnalisisNoDisponible),
        ([b"stream: error ERROR\0"], clamav.AnalisisNoDisponible),
    ],
)
def test_clamav_exige_veredicto_completo(monkeypatch, fragmentos, espera):
    canal = Mock()
    canal.recv.side_effect = [*fragmentos, b""]
    canal.__enter__ = Mock(return_value=canal)
    canal.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(clamav.socket, "create_connection", Mock(return_value=canal))
    monkeypatch.setattr(
        clamav,
        "get_settings",
        lambda: Mock(documentos_clamav_host="localhost", documentos_clamav_port=3310),
    )
    datos = b"test"
    if espera is None:
        clamav.analizar_clamav(datos)
    else:
        with pytest.raises(espera):
            clamav.analizar_clamav(datos)
    assert [item.args[0] for item in canal.sendall.call_args_list] == [
        b"zINSTREAM\0\0\0\0\x04",
        datos,
        b"\0\0\0\0",
    ]


def test_contenido_no_se_entrega_si_falla_auditoria(monkeypatch):
    usuario = cast(Usuario, Mock())
    conn = cast(Connection, Mock())
    monkeypatch.setattr(archivos, "_cliente", Mock())
    monkeypatch.setattr(
        archivos,
        "_archivo",
        Mock(
            return_value={
                "estadoAnalisis": "Limpio",
                "clave": "objeto",
                "tipoContenido": "image/png",
                "nombreOriginal": "evidencia.png",
                "hash": archivos.sha256(b"evidencia").digest(),
            }
        ),
    )
    almacen = Mock()
    almacen.leer.return_value = Documento(b"evidencia", "image/png")
    monkeypatch.setattr(archivos, "obtener_servicio", lambda: almacen)

    @contextmanager
    def no_persiste():
        raise SQLAlchemyError("fallo simulado")
        yield

    monkeypatch.setattr(archivos, "get_engine", lambda _: Mock(begin=no_persiste))
    responder = Mock()
    monkeypatch.setattr(archivos, "respuesta_documento", responder)
    with pytest.raises(HTTPException) as error:
        archivos.contenido(42, 1, conn, usuario, _peticion())
    assert error.value.status_code == 503
    responder.assert_not_called()


def test_acceso_directo_a_archivo_exige_permiso_y_audita_ambos_resultados(
    monkeypatch, eventos_auditados
):
    app = FastAPI()
    app.add_middleware(AccesoDenegadoMiddleware)
    app.include_router(
        archivos.router, prefix="/api/v1/clientes", dependencies=[Depends(require_auth)]
    )
    monkeypatch.setattr(funciones, "activa", lambda: False)
    monkeypatch.setattr(
        "app.core.security.secciones.verificar_seccion", lambda *_: None
    )
    usuario = Usuario(
        id_usuario="user_local",
        id_sesion="sesion_local",
        id_organizacion=None,
        nombre="Asesora",
        email="asesora@example.invalid",
        roles=("ASESOR",),
        permisos=(),
        id_interno=7,
    )

    async def identidad(request: Request):
        request.state.usuario = usuario
        return usuario

    async def sql_falso():
        return Mock()

    app.dependency_overrides[usuario_actual] = identidad
    app.dependency_overrides[archivos.cooperativa] = sql_falso
    verificar = Mock()
    monkeypatch.setattr(archivos, "_cliente", verificar)
    monkeypatch.setattr(
        archivos,
        "_archivo",
        lambda *_: {
            "estadoAnalisis": "Limpio",
            "clave": "opaca",
            "tipoContenido": "image/png",
            "nombreOriginal": "respaldo.png",
            "hash": archivos.sha256(b"contenido").digest(),
        },
    )
    almacen = Mock()
    almacen.leer.return_value = Documento(b"contenido", "image/png")
    monkeypatch.setattr(archivos, "obtener_servicio", lambda: almacen)

    @contextmanager
    def transaccion():
        yield Mock()

    monkeypatch.setattr(archivos, "get_engine", lambda _: Mock(begin=transaccion))
    monkeypatch.setattr(
        archivos.audit,
        "registrar_en_transaccion",
        lambda _, evento: eventos_auditados.append(evento),
    )

    async def probar():
        nonlocal usuario
        ruta = "/api/v1/clientes/42/archivos/9/contenido"
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as cliente:
            denegado = await cliente.get(ruta)
            assert denegado.status_code == 403
            verificar.assert_not_called()
            almacen.leer.assert_not_called()
            assert eventos_auditados[-1].accion == "ACCESO_DENEGADO"
            assert eventos_auditados[-1].usuario == 7
            usuario = replace(usuario, permisos=("cli-archivo-ver",))
            permitido = await cliente.get(ruta)

        assert permitido.status_code == 200
        assert permitido.content == b"contenido"
        assert (
            permitido.headers["content-disposition"]
            == 'attachment; filename="respaldo.png"'
        )
        evento = eventos_auditados[-1]
        assert (evento.accion, evento.usuario, evento.id_registro) == (
            "CLI_ARCHIVO_VISTO",
            7,
            "9",
        )
        assert evento.cambios == {"idCliente": 42, "idArchivo": 9}

    asyncio.run(probar())


def test_reemplazo_desactualizado_compensa_el_archivo_nuevo(monkeypatch):
    conn = Mock()
    usuario = Mock()
    almacen = Mock()
    almacen.guardar.return_value = Referencia(
        "nuevo", "aa" * 32, 7, "image/png", "Limpio"
    )
    conn.execute.return_value.scalar_one_or_none.return_value = "OTRO"
    monkeypatch.setattr(archivos, "_cliente", Mock())
    monkeypatch.setattr(archivos, "_limite", lambda _: archivos.MAX_BYTES)
    monkeypatch.setattr(
        archivos,
        "_archivo",
        lambda *_: {
            "idArchivo": 5,
            "claseDocumento": "OTRO",
            "version": 1,
            "reemplazado": True,
        },
    )
    monkeypatch.setattr(archivos, "obtener_servicio", lambda: almacen)
    carga = archivos.CargaArchivo(
        clase="OTRO", nombre="adjunto.png", contenido=b"adjunto", reemplaza=5
    )

    with pytest.raises(HTTPException) as error:
        archivos.subir(42, conn, usuario, _peticion(), carga)

    assert error.value.status_code == 409
    assert conn.execute.call_count == 1
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()
    almacen.eliminar.assert_called_once_with("nuevo")


def test_limpieza_conserva_objetos_con_metadatos_historicos(monkeypatch):
    mongo = Mock()
    cursor = Mock()
    cursor.__enter__ = Mock(return_value=cursor)
    cursor.__exit__ = Mock(return_value=False)
    cursor.to_list.side_effect = [[{"_id": "historico"}, {"_id": "huerfano"}], []]
    mongo.find.return_value.batch_size.return_value = cursor
    mongo.delete_many.return_value.deleted_count = 1
    conn = Mock()
    conn.execute.return_value.scalars.return_value = ["historico"]

    @contextmanager
    def conexion():
        yield conn

    monkeypatch.setattr(
        archivos_huerfanos,
        "get_settings",
        lambda: Mock(creditos_omitir_mongo_plan_pdf=False),
    )
    monkeypatch.setattr(archivos_huerfanos, "coleccion", lambda _: mongo)
    monkeypatch.setattr(
        archivos_huerfanos, "get_engine", lambda _: Mock(connect=conexion)
    )
    conteo = archivos_huerfanos.ejecutar()

    assert (conteo.procesados, conteo.modificados) == (2, 1)
    filtro = mongo.delete_many.call_args.args[0]
    assert filtro["origen"] == {"$in": [archivos.ORIGEN, "notificaciones", "gobierno"]}
    # Un archivo recién subido aún puede estar por registrarse: no se toca en 24 horas
    for usado in (filtro, mongo.find.call_args.args[0]):
        plazo = datetime.now(UTC) - usado["creadoEn"]["$lt"]
        assert timedelta(hours=24) <= plazo < timedelta(hours=24, minutes=5)
    assert filtro["_id"] == {"$in": ["huerfano"]}


def test_descarga_rechaza_documento_con_hash_distinto(monkeypatch):
    monkeypatch.setattr(archivos, "_cliente", Mock())
    monkeypatch.setattr(
        archivos,
        "_archivo",
        lambda *_: {
            "estadoAnalisis": "Limpio",
            "clave": "opaca",
            "tipoContenido": "image/png",
            "hash": archivos.sha256(b"original").digest(),
        },
    )
    almacen = Mock()
    almacen.leer.return_value = Documento(b"distinto", "image/png")
    monkeypatch.setattr(archivos, "obtener_servicio", lambda: almacen)
    auditoria = Mock()
    monkeypatch.setattr(archivos, "_auditar", auditoria)

    with pytest.raises(HTTPException) as error:
        archivos.contenido(42, 9, Mock(), Mock(), _peticion())

    assert error.value.status_code == 503
    auditoria.assert_not_called()


def test_archivo_usa_alcance_operativo_en_sql(monkeypatch):
    agencia = Mock(return_value="003")
    monkeypatch.setattr(archivos, "agencia_de_consulta", agencia)
    conn = Mock()
    conn.execute.return_value.mappings.return_value.first.return_value = None
    usuario = Mock()

    with pytest.raises(HTTPException) as error:
        archivos._cliente(conn, 42, usuario, escribir=True)

    assert error.value.status_code == 404
    consulta, parametros = conn.execute.call_args.args
    assert "IdAgenciaRegistro=:agencia" in str(consulta)
    assert "UPDLOCK, HOLDLOCK" in str(consulta)
    assert parametros == {"cliente": 42, "agencia": "003"}
    agencia.assert_called_once_with(usuario, None)


@pytest.mark.parametrize("ruta", ["listar", "contenido"])
def test_otra_agencia_consulta_los_archivos_como_la_ficha(monkeypatch, ruta):
    agencia = Mock(return_value="003")
    monkeypatch.setattr(archivos, "agencia_de_consulta", agencia)
    conn = Mock()
    conn.execute.return_value.mappings.return_value.first.return_value = None

    with pytest.raises(HTTPException):  # sin fila: solo interesa la consulta
        if ruta == "listar":
            archivos.listar(42, conn, Mock(), _peticion())
        else:
            archivos.contenido(42, 9, conn, Mock(), _peticion())

    assert conn.execute.call_args.args[1] == {"cliente": 42, "agencia": None}
    agencia.assert_not_called()


@pytest.mark.parametrize("ruta", ["", "/9/contenido"])
def test_sin_permiso_de_archivos_no_se_consultan(ruta):
    simular_sesion(app, replace(usuario_con_roles("CAJERO"), permisos=()))
    app.dependency_overrides[cooperativa] = lambda: Mock()
    try:
        r = TestClient(app).get(f"/api/v1/clientes/42/archivos{ruta}")
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 403, r.text


def test_respaldo_tutor_debe_ser_version_limpia_de_la_misma_ficha():
    from app.modules.clientes.habilitacion import respaldo_limpio

    conn = Mock()
    conn.execute.return_value.first.return_value = None
    assert not respaldo_limpio(conn, 42, 9)
    consulta, parametros = conn.execute.call_args.args
    assert "ClaseDocumento='RESPALDO_TUTOR'" in str(consulta)
    assert "EstadoAnalisis='Limpio'" in str(consulta)
    assert parametros == {"cliente": 42, "archivo": 9}


@pytest.mark.parametrize("estado", ["Pendiente", "Rechazado"])
def test_no_lee_en_mongo_archivo_no_limpio(monkeypatch, estado):
    monkeypatch.setattr(archivos, "_cliente", Mock())
    monkeypatch.setattr(archivos, "_archivo", lambda *_: {"estadoAnalisis": estado})
    servicio = Mock()
    monkeypatch.setattr(archivos, "obtener_servicio", servicio)

    with pytest.raises(HTTPException) as error:
        archivos.contenido(42, 9, Mock(), Mock(), _peticion())

    assert error.value.status_code == 409
    servicio.assert_not_called()


def test_caida_de_mongo_responde_503_en_carga_y_descarga(monkeypatch):
    from app.core.documentos import AlmacenamientoNoDisponible

    monkeypatch.setattr(archivos, "_cliente", Mock())
    monkeypatch.setattr(archivos, "_limite", lambda _: archivos.MAX_BYTES)
    monkeypatch.setattr(archivos, "_archivo", lambda *_: {"estadoAnalisis": "Limpio"})
    monkeypatch.setattr(
        archivos, "obtener_servicio", Mock(side_effect=AlmacenamientoNoDisponible)
    )
    conn = Mock()
    carga = archivos.CargaArchivo(
        clase="OTRO", nombre="qa.png", contenido=b"ficticio", reemplaza=None
    )

    with pytest.raises(HTTPException) as subida:
        archivos.subir(42, conn, Mock(), _peticion(), carga)
    with pytest.raises(HTTPException) as descarga:
        archivos.contenido(42, 9, conn, Mock(), _peticion())

    for error in (subida, descarga):
        assert error.value.status_code == 503
        detalle = cast(dict[str, str], error.value.detail)
        assert isinstance(detalle, dict)
        assert detalle["code"] == "ALMACENAMIENTO_NO_DISPONIBLE"
    conn.commit.assert_not_called()


def test_limpieza_no_toca_mongo_si_esta_omitido(monkeypatch):
    def no_abrir(_):
        raise AssertionError("No se debe usar MongoDB")

    monkeypatch.setattr(
        archivos_huerfanos,
        "get_settings",
        lambda: Mock(creditos_omitir_mongo_plan_pdf=True),
    )
    monkeypatch.setattr(archivos_huerfanos, "coleccion", no_abrir)
    conteo = archivos_huerfanos.ejecutar()
    assert (conteo.procesados, conteo.modificados, conteo.errores) == (0, 0, 0)


def test_catalogo_anuncia_que_mongo_esta_omitido(monkeypatch):
    conn = Mock()
    conn.execute.return_value.mappings.return_value = []
    monkeypatch.setattr(archivos, "_limite", lambda _: 1024)
    for omitido in (True, False):
        monkeypatch.setattr(
            archivos,
            "get_settings",
            lambda omitido=omitido: Mock(creditos_omitir_mongo_plan_pdf=omitido),
        )
        assert archivos._catalogo(conn).almacenamientoOmitido is omitido


# REQ asvs 15.2.2
@pytest.mark.parametrize("legible", [True, False])
def test_limpieza_conserva_los_pdf_de_plantillas_en_uso(monkeypatch, legible):
    """Recoge los sueltos; si no puede comprobarlo, no borra nada."""
    mongo = Mock()
    cursor = Mock()
    cursor.__enter__ = Mock(return_value=cursor)
    cursor.__exit__ = Mock(return_value=False)
    cursor.to_list.side_effect = [[{"_id": "en_uso"}, {"_id": "suelto"}], []]
    mongo.find.return_value.batch_size.return_value = cursor
    mongo.delete_many.return_value.deleted_count = 1

    def consultar(sql, _params):
        de_avisos = "Notificaciones.PlantillaAdjunto" in str(sql)
        if de_avisos and not legible:
            raise RuntimeError("tabla no disponible")
        return Mock(scalars=lambda: ["en_uso"] if de_avisos else [])

    @contextmanager
    def conexion():
        yield Mock(execute=consultar)

    monkeypatch.setattr(
        archivos_huerfanos,
        "get_settings",
        lambda: Mock(creditos_omitir_mongo_plan_pdf=False),
    )
    monkeypatch.setattr(archivos_huerfanos, "coleccion", lambda _: mongo)
    monkeypatch.setattr(
        archivos_huerfanos, "get_engine", lambda _: Mock(connect=conexion)
    )
    if legible:
        archivos_huerfanos.ejecutar()
        assert mongo.delete_many.call_args.args[0]["_id"] == {"$in": ["suelto"]}
    else:
        with pytest.raises(RuntimeError):
            archivos_huerfanos.ejecutar()
        mongo.delete_many.assert_not_called()


def test_limpieza_conserva_los_papeles_de_gobierno(monkeypatch):
    mongo = Mock()
    cursor = Mock()
    cursor.__enter__ = Mock(return_value=cursor)
    cursor.__exit__ = Mock(return_value=False)
    cursor.to_list.side_effect = [[{"_id": "acta"}, {"_id": "suelto"}], []]
    mongo.find.return_value.batch_size.return_value = cursor
    mongo.delete_many.return_value.deleted_count = 1

    def consultar(sql, _params):
        de_gobierno = "Organizacion.DocumentoGobierno" in str(sql)
        return Mock(scalars=lambda: ["acta"] if de_gobierno else [])

    @contextmanager
    def conexion():
        yield Mock(execute=consultar)

    monkeypatch.setattr(
        archivos_huerfanos,
        "get_settings",
        lambda: Mock(creditos_omitir_mongo_plan_pdf=False),
    )
    monkeypatch.setattr(archivos_huerfanos, "coleccion", lambda _: mongo)
    monkeypatch.setattr(
        archivos_huerfanos, "get_engine", lambda _: Mock(connect=conexion)
    )
    archivos_huerfanos.ejecutar()
    assert mongo.delete_many.call_args.args[0]["_id"] == {"$in": ["suelto"]}


def test_huerfanos_conserva_lo_referido_por_otra_entidad(monkeypatch):
    mongo = Mock()
    cursor = Mock()
    cursor.__enter__ = Mock(return_value=cursor)
    cursor.__exit__ = Mock(return_value=False)
    cursor.to_list.side_effect = [[{"_id": "de_la_dos"}, {"_id": "huerfano"}], []]
    mongo.find.return_value.batch_size.return_value = cursor
    mongo.delete_many.return_value.deleted_count = 1

    @contextmanager
    def conexion():
        conn = Mock()
        actual = entidad_actual._id_para_conexion()
        conn.execute.return_value.scalars.return_value = (
            ["de_la_dos"] if actual == 2 else []
        )
        yield conn

    monkeypatch.setattr(
        archivos_huerfanos,
        "get_settings",
        lambda: Mock(creditos_omitir_mongo_plan_pdf=False),
    )
    monkeypatch.setattr(archivos_huerfanos, "coleccion", lambda _: mongo)
    monkeypatch.setattr(
        archivos_huerfanos, "get_engine", lambda _: Mock(connect=conexion)
    )
    # La 2 está inactiva: sus archivos también se conservan
    monkeypatch.setattr(
        archivos_huerfanos,
        "registro",
        lambda: [Entidad(1), Entidad(2, activa=False)],
    )
    archivos_huerfanos.ejecutar()
    assert mongo.delete_many.call_args.args[0]["_id"] == {"$in": ["huerfano"]}
