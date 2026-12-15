import asyncio
import hashlib
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException, Request

from app.modules.aprobaciones.identidad import Actor
from app.modules.interbancarias import archivo_recibido as archivo
from app.modules.interbancarias import recepcion
from app.modules.interbancarias import router as api

CABECERA = b"cuenta_destino,monto,ordenante,referencia\r\n"
LINEA = b'0012345,3.20,"Nombre, QA",ref-01\r\n'


@pytest.mark.parametrize("max_lineas", [100, None, True, 5001])
def test_limite_por_agencia_usa_e009_y_falla_cerrado(max_lineas, monkeypatch):
    conn = Mock()
    fecha = date(2026, 12, 12)
    leer = Mock(side_effect=(archivo.MAX_BYTES, max_lineas))
    monkeypatch.setattr(archivo, "valor", leer)

    if max_lineas == 100:
        assert archivo.limites(conn, fecha, "002") == (archivo.MAX_BYTES, 100)
    else:
        with pytest.raises(HTTPException) as error:
            archivo.limites(conn, fecha, "002")
        assert error.value.status_code == 503

    assert [llamada.args for llamada in leer.call_args_list] == [
        (conn, "TIB_ARCHIVO_MAX_BYTES", fecha, "002"),
        (conn, "TIB_ARCHIVO_MAX_LINEAS", fecha, "002"),
    ]


@pytest.mark.parametrize(
    "contenido",
    [
        b"PK\x03\x04",
        CABECERA,
        b"otra,monto,ordenante,referencia\r\n" + LINEA,
        CABECERA + b"0012345,0.00,QA,AB\n",
        CABECERA + b"0012345,3.2,QA,AB\n",
        CABECERA + b'0012345,3.20,"QA,AB\n',
        CABECERA + b"0012345,3.20,QA,@@\n",
        CABECERA + b"0012345,3.20,QA,AB,extra\n",
        CABECERA + b"0012345,3.20,\xff,AB\n",
        CABECERA + b'0012345,3.20,"QA\nNO",AB\n',
    ],
)
def test_csv_invalido(contenido):
    with pytest.raises(HTTPException) as error:
        archivo.analizar(contenido, 1048576, 5000)
    assert error.value.status_code == 422


def test_maximo_y_huella_de_contenido_no_trasladan_datos_a_e008():
    contenido = CABECERA + b"".join(
        f"0012345,1.00,Nombre QA,R{i}\r\n".encode() for i in range(5000)
    )
    filas = archivo.analizar(contenido, 1048576, 5000)
    assert filas[-1].referencia == "R4999"
    prevalidacion = recepcion.prevalidar(filas, {"R23"}, {})
    assert prevalidacion[23]["Validacion"] == "REFERENCIA_DUPLICADA"
    assert prevalidacion[24]["Validacion"] == "CUENTA_NO_ENCONTRADA"
    firma = recepcion.huella(prevalidacion)
    assert len(firma) == hashlib.sha256().digest_size
    prevalidacion[24]["Monto"] += 1
    assert recepcion.huella(prevalidacion) != firma
    for max_bytes, max_lineas in ((len(contenido) - 1, 5000), (1048576, 4999)):
        with pytest.raises(HTTPException) as error:
            archivo.analizar(contenido, max_bytes, max_lineas)
        assert error.value.status_code == 413


def _request(fragmentos, tipo=b"multipart/form-data; boundary=QA", longitud=None):
    lecturas = []
    pendientes = iter(fragmentos)

    async def recibir():
        fragmento = next(pendientes, b"")
        lecturas.append(fragmento)
        return {"type": "http.request", "body": fragmento, "more_body": bool(fragmento)}

    headers = [(b"content-type", tipo)]
    if longitud is not None:
        headers.append((b"content-length", longitud))
    return Request({"type": "http", "headers": headers}, receive=recibir), lecturas


def test_acepta_exactamente_un_mib_y_cinco_mil_registros():
    prefijo = b"0012345,1.00," + b"A" * 150 + b","
    registros = archivo.MAX_LINEAS
    ancho, extra = divmod(archivo.MAX_BYTES - len(CABECERA), registros)
    filas = [
        prefijo
        + f"R{i:05d}".encode().ljust(ancho + (i < extra) - len(prefijo) - 2, b"X")
        + b"\r\n"
        for i in range(registros)
    ]
    contenido = CABECERA + b"".join(filas)
    assert len(contenido) == archivo.MAX_BYTES
    assert len(archivo.analizar(contenido, archivo.MAX_BYTES, registros)) == registros
    with pytest.raises(HTTPException) as error:
        archivo.analizar(contenido + b"X", archivo.MAX_BYTES, registros)
    assert error.value.status_code == 413


def _partes(nombre=b"carga.csv", mime=b"text/csv"):
    return (
        b'--QA\r\nContent-Disposition: form-data; name="archivo"; filename="'
        + nombre
        + b'"\r\nContent-Type: '
        + mime
        + b"\r\n\r\n"
    )


def test_multipart_valida_antes_de_leer_el_contenido_y_en_stream():
    req, lecturas = _request([_partes() + CABECERA, LINEA, b"\r\n--QA--\r\n"])
    assert asyncio.run(archivo.recibir(req, 100)) == CABECERA + LINEA
    assert len(lecturas) == 4
    for parte in (_partes(b"carga.exe"), _partes(mime=b"application/zip")):
        req, lecturas = _request([parte, CABECERA + LINEA])
        with pytest.raises(HTTPException) as error:
            asyncio.run(archivo.recibir(req, 100))
        assert error.value.status_code == 422
        assert lecturas == [parte]
    req, lecturas = _request([_partes(), b"0123456789", b"0123456789", b"posterior"])
    with pytest.raises(HTTPException) as error:
        asyncio.run(archivo.recibir(req, 12))
    assert error.value.status_code == 413
    assert b"posterior" not in lecturas


def test_exceso_declarado_y_tipo_externo_no_leen_el_cuerpo():
    for tipo, longitud, codigo in [
        (b"application/zip", None, 422),
        (b"multipart/form-data; boundary=QA", b"9000000", 413),
    ]:
        req, lecturas = _request([b"contenido"], tipo, longitud)
        with pytest.raises(HTTPException) as error:
            asyncio.run(archivo.recibir(req, 300))
        assert error.value.status_code == codigo
        assert not lecturas


@pytest.mark.parametrize("agencia", ["001", "002"])
def test_endpoint_no_lee_el_archivo_sin_permiso_o_agencia(agencia):
    usuario = Mock()
    usuario.agencia.return_value = agencia
    actor = Actor("revisor", "org", None, 13, ("SUPERVISOR",), frozenset(), ("001",))
    cola = MagicMock()
    req, lecturas = _request([b"no se debe leer"])
    with pytest.raises(HTTPException) as error:
        asyncio.run(api.recibir_lote(req, usuario, actor, cola, "clave"))
    assert error.value.status_code == 403
    assert not lecturas
    cola.cooperativa.connect.assert_not_called()
    cola.cooperativa.begin.assert_not_called()


def test_endpoint_aplica_limite_de_agencia_y_devuelve_el_comprobante_de_recepcion(
    monkeypatch,
):
    usuario = Mock()
    usuario.agencia.return_value = "001"
    actor = Actor(
        "preparador",
        "org",
        None,
        13,
        ("SUPERVISOR",),
        frozenset({recepcion.PREPARAR}),
        ("001",),
    )
    cola = MagicMock()
    lector = cola.cooperativa.connect.return_value.__enter__.return_value
    escritura = cola.cooperativa.begin.return_value.__enter__.return_value
    cuerpo = CABECERA + LINEA
    firma = hashlib.sha256(cuerpo).digest()
    fecha = datetime(2026, 12, 12, 9)
    monkeypatch.setattr(api.nucleo, "reloj", Mock(return_value=fecha))
    limites = Mock(return_value=(len(cuerpo), 100))
    presentar = Mock(return_value=44)
    detalle = Mock(
        return_value=(
            {
                "Estado": "Pendiente",
                "Cantidad": 1,
                "MontoTotal": Decimal("3.20"),
                "HashArchivo": firma,
                "VersionFormato": "TIB-SIM-1",
                "IdSolicitudRecepcion": None,
            },
            [
                {
                    "Tipo": "Publicar",
                    "IdSolicitud": 23,
                    "Resultado": "Pendiente",
                    "Estado": "Hecho",
                }
            ],
        )
    )
    monkeypatch.setattr(archivo, "limites", limites)
    monkeypatch.setattr(recepcion, "presentar", presentar)
    monkeypatch.setattr(recepcion, "detalle", detalle)
    req, _ = _request([_partes() + CABECERA, LINEA, b"\r\n--QA--\r\n"])

    lote = asyncio.run(api.recibir_lote(req, usuario, actor, cola, "clave"))
    limites.assert_called_once_with(lector, fecha.date(), "001")
    presentar.assert_called_once_with(escritura, actor, "001", "clave", cuerpo)
    detalle.assert_called_once_with(escritura, actor, "001", 44)
    assert (lote.id_lote, lote.id_solicitud, lote.cantidad) == (44, 23, 1)
    assert lote.sha256 == firma.hex() and lote.estado_recuperacion == "Hecho"

    limites.return_value = (len(cuerpo) - 1, 100)
    req, _ = _request([_partes() + CABECERA, LINEA, b"\r\n--QA--\r\n"])
    with pytest.raises(HTTPException) as error:
        asyncio.run(api.recibir_lote(req, usuario, actor, cola, "otra-clave"))
    assert error.value.status_code == 413
    presentar.assert_called_once()
