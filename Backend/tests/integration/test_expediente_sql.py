"""GOB-I01 (#1020) · Expediente y sus dos puertas por la API, en SQL Server real.

El laboratorio es el de test_comites_sql.py (dos cooperativas y personal); los archivos
van a un almacén en memoria.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from datetime import timedelta
from threading import Barrier, BrokenBarrierError
from typing import Any

import pytest
from sqlalchemy.exc import DBAPIError

from app.core.database import entidad
from app.core.documentos.almacen import AlmacenMemoria
from app.core.documentos.servicio import ServicioDocumentos
from app.core.pdf import DocumentoPdf
from app.modules.clientes import archivos_huerfanos
from app.modules.creditos import vencimientos_cuotas
from app.modules.organizacion import comites, expediente, gobierno, socios
from tests.integration import test_gobierno_sql as base
from tests.integration.test_comites_sql import (
    Api,
    _limpio,
    directorio,
    motor,
    una,
)
from tests.integration.test_notificaciones_sql import pytestmark

__all__ = ["_limpio", "directorio", "motor", "pytestmark", "una"]

HOY = base.HOY
PDF = DocumentoPdf("Prueba").contenido()
_MIGRACIONES = base._POSTERIORES[2:]


@pytest.fixture(autouse=True)
def _archivos(motor, monkeypatch) -> AlmacenMemoria:
    almacen = AlmacenMemoria()
    monkeypatch.setattr(
        expediente,
        "obtener_servicio",
        lambda: ServicioDocumentos(almacen, bytes(32), 5 << 20, entidad.id_actual()),
    )
    monkeypatch.setattr(expediente, "analizar_clamav", lambda _contenido: None)
    for numero in (1, 2):
        base._sql(
            motor,
            "DELETE Clientes.ClienteRelacion; DELETE Credito.CreditoCuota; "
            "DELETE Credito.Credito",
            numero,
        )
    return almacen


@pytest.fixture
def segmento(monkeypatch):
    def fijar(numero: int | None) -> None:
        monkeypatch.setattr(comites, "_segmento", lambda conn, fecha: numero)

    return fijar


# --- Ayudas ----------------------------------------------------------------------------


def _pendiente(api: Api, organo: int, cliente: int, estado: int = 201, **otros):
    r = api.miembro(organo, cliente, "2026-01-10", estado, fechaRegistro=None, **otros)
    return r["miembro"]["idMiembro"] if estado == 201 else r


def _registrar(api: Api, id_: int, estado: int = 200, version: int = 1):
    cuerpo = {"fechaRegistro": "2026-02-01", "version": version}
    return api.post(f"/miembros/{id_}/registro", estado, **cuerpo)


def _subir(
    api: Api,
    id_: int,
    clase: str,
    estado: int = 201,
    coleccion: str = "miembros",
    contenido: bytes = PDF,
    **campos,
):
    datos = {"clase": clase, "fecha": "2026-01-05"}
    if clase == "Capacitacion":
        datos["horas"] = "60"
    if clase == "Titulo":
        datos |= {"nivel": "Tercer", "afin": "true"}
    datos |= campos
    r = api.pedir(
        "POST",
        f"/{coleccion}/{id_}/documentos",
        data={k: v for k, v in datos.items() if v is not None},
        files={"archivo": ("papel.pdf", contenido, "application/pdf")},
    )
    assert r.status_code == estado, r.text
    if estado >= 400:
        assert r.json()["traceId"] == r.headers["X-Request-Id"]
    return r.json()


def _respuestas(cargo: str | None = None, tipo: str | None = None, **si) -> dict:
    cuerpo = base.sin_impedimentos(cargo, tipo)
    for r in cuerpo["impedimentos"]:
        if r["codigo"] in si:
            r |= {"declarado": True, "fechaHecho": si[r["codigo"]]}
    return cuerpo


def _declarar(api: Api, id_: int, cargo: str = "Vocal", estado: int = 201, **si):
    cuerpo = _respuestas(cargo, **si) | {"motivo": "Alta"}
    return api.post(f"/miembros/{id_}/declaraciones", estado, **cuerpo)


def _completar(api: Api, id_: int, cargo: str = "Vocal", titulo: bool = True) -> None:
    _declarar(api, id_, cargo)
    clases = ["Capacitacion"]
    if cargo == "Vocal":
        clases += list(expediente.reglas.PAPELES_VOCAL)
    if titulo:
        clases.append("Titulo")
    for clase in clases:
        _subir(api, id_, clase)


def _ver(api: Api, id_: int, coleccion: str = "miembros") -> dict:
    r = api.pedir("GET", f"/{coleccion}/{id_}/expediente")
    assert r.status_code == 200, r.text
    return r.json()


def _faltan(datos: dict) -> set[str]:
    return {f["codigo"] for f in datos["faltantes"]}


def _avisos(datos: dict) -> set[str]:
    return {a["codigo"] for a in datos["avisos"]}


def _fila(datos: dict, clave: str, id_: int) -> dict:
    [fila] = [f for f in datos if f[clave] == id_]
    return fila


def _casados(motor, a: int, b: int) -> None:
    base._sql(
        motor,
        "INSERT Clientes.ClienteRelacion (IdCliente, IdClienteRelacionado, "
        f"TipoRelacion, FechaInicio) VALUES ({a:d}, {b:d}, 'Conyuge', '2020-01-01')",
    )


def _pariente(api: Api, id_: int, otro: int, estado: int = 201, **campos):
    cuerpo = {"idMiembro": otro, "vinculo": "Consanguinidad", "grado": 2} | campos
    return api.post(f"/miembros/{id_}/parentescos", estado, **cuerpo)


def _representantes(api: Api) -> int:
    return api.organo("AsambleaGeneral", modalidadAsamblea="Representantes")


def _anotar(api: Api, organo: int, cliente: int) -> int:
    """Vocal ya registrado, con su expediente completo."""
    id_ = _pendiente(api, organo, cliente)
    _completar(api, id_)
    _registrar(api, id_)
    return id_


# --- La segunda puerta -----------------------------------------------------------------


def test_el_registro_exige_declaracion_y_papeles(una, segmento):
    segmento(1)
    adm = una.organo()
    alta = una.miembro(adm, 6, "2026-01-10", fechaRegistro=None)
    id_ = alta["miembro"]["idMiembro"]
    assert _avisos(alta) == {"DECLARACION_PENDIENTE"}
    error = _registrar(una, id_, 409)
    assert error["code"] == "EXPEDIENTE_INCOMPLETO"
    assert error["detail"] == (
        "Expediente incompleto. Falta: declaración de impedimentos; 60 horas de "
        "capacitación de los últimos 3 años (constan 0); declaración juramentada; "
        "formulario; ficha; convocatoria; acta de elección; certificado de estar al día."
    )
    _declarar(una, id_)
    _subir(una, id_, "Capacitacion", horas="59")
    for clase in expediente.reglas.PAPELES_VOCAL:
        _subir(una, id_, clase)
    assert _faltan(_ver(una, id_)) == {"CAPACITACION_INSUFICIENTE"}
    assert _registrar(una, id_, 409)["code"] == "EXPEDIENTE_INCOMPLETO"
    fila = _fila(una.ver()["miembros"], "idMiembro", id_)
    assert fila["expedienteCompleto"] is False
    _subir(una, id_, "Capacitacion", horas="1")
    _registrar(una, id_)
    datos = _ver(una, id_)
    assert datos["completo"] is True and datos["faltantes"] == []
    assert datos["noComprobado"] == []
    assert datos["declaracion"]["motivo"] == "Alta"
    assert datos["codigosImpedimento"] == expediente.reglas.codigos("Vocal")
    assert "Titulo" in datos["clasesDocumento"]
    documento = datos["documentos"][0]
    assert documento == {
        "idDocumento": documento["idDocumento"],
        "clase": "Capacitacion",
        "nombre": "papel.pdf",
        "tamanoBytes": len(PDF),
        "fecha": "2026-01-05",
        "horas": 59,
        "nivel": None,
        "afin": None,
        "version": 1,
    }
    consulta = una.ver()
    assert _fila(consulta["miembros"], "idMiembro", id_)["expedienteCompleto"] is True
    assert "EXPEDIENTE_INCOMPLETO" not in _avisos(consulta)


def test_el_alta_con_fecha_de_registro_pide_guardar_sin_ella(una, segmento):
    segmento(4)
    adm, gerencia = una.organo(), una.organo("Gerencia")
    cuerpo = {
        "idOrgano": adm,
        "idCliente": 6,
        "cargo": "Vocal",
        "calidad": "Principal",
        "fechaEleccion": "2026-03-10",
        "fechaRegistro": "2026-03-10",
        "declaracion": _respuestas("Vocal"),
    }
    error = una.post("/miembros", 409, **cuerpo)
    assert error["code"] == "EXPEDIENTE_INCOMPLETO"
    assert error["detail"].endswith(
        "Guarde sin fecha de registro y adjunte los papeles."
    )
    assert una.ver()["miembros"] == []
    # El gerente solo necesita su declaración
    gerente = cuerpo | {
        "idOrgano": gerencia,
        "cargo": "Gerente",
        "calidad": None,
        "declaracion": None,
    }
    error = una.post("/miembros", 409, **gerente)
    assert "declaración de impedimentos" in error["detail"]
    una.post("/miembros", 201, **gerente | {"declaracion": _respuestas("Gerente")})


def test_quien_ya_estaba_sin_papeles_conserva_el_cargo_y_avisa(una, segmento):
    segmento(4)
    adm = una.organo()
    id_ = una.miembro(adm, 6, "2026-03-10")["miembro"]["idMiembro"]
    base._sql(una.motor, base._VACIAR_EXPEDIENTE)
    datos = una.ver()
    fila = _fila(datos["miembros"], "idMiembro", id_)
    assert (fila["estado"], fila["expedienteCompleto"]) == ("Vigente", False)
    [aviso] = [a for a in datos["avisos"] if a["codigo"] == "EXPEDIENTE_INCOMPLETO"]
    assert (aviso["idMiembro"], aviso["parametros"]) == (id_, {})


def test_quien_asume_hereda_el_expediente_de_su_suplencia(una, segmento):
    segmento(4)
    adm = una.organo()
    titular = _anotar(una, adm, 6)
    suplente = _pendiente(una, adm, 7, calidad="Suplente", idPrincipal=titular)
    _completar(una, suplente)
    _registrar(una, suplente)
    asume = una.post(
        f"/miembros/{titular}/cese",
        200,
        fechaCese="2026-06-01",
        causa="Renuncia",
        version=2,
    )["asume"]["idMiembro"]
    assert _ver(una, asume)["completo"] is True
    una.post(f"/miembros/{asume}/registro", 200, fechaRegistro="2026-07-01", version=1)


def test_la_antiguedad_del_estatuto_rige_si_es_mayor(una, segmento):
    segmento(4)
    adm = una.organo(antiguedadMinimaAnios=20)
    [organo] = una.ver()["organos"]
    assert organo["antiguedadMinimaAnios"] == 20
    id_ = _pendiente(una, adm, 6)
    _completar(una, id_)
    error = _registrar(una, id_, 409)
    assert error["detail"].endswith("20 años como cliente antes de la elección.")
    base._sql(
        una.motor, "UPDATE Organizacion.OrganoGobierno SET AntiguedadMinimaAnios = 16"
    )
    _registrar(una, id_)
    cuerpo = {"nombre": "V", "atribuciones": "x", "principalesEstatuto": 3}
    cuerpo |= {"tipo": "ConsejoVigilancia", "aniosPeriodo": 4}
    una.post("/organos", 400, **cuerpo, antiguedadMinimaAnios=21)


def test_los_titulados_minimos_se_cuentan_por_calidad(una, segmento):
    segmento(1)
    vigilancia = una.organo("ConsejoVigilancia", principalesEstatuto=3)
    primero = _pendiente(una, vigilancia, 6)
    _completar(una, primero, titulo=False)
    _registrar(una, primero)
    aviso = [a for a in una.ver()["avisos"] if a["codigo"] == "TITULADOS_INSUFICIENTES"]
    assert [a["parametros"] for a in aviso] == [
        {"calidad": "Principal", "actual": 0, "minimo": 2}
    ]
    segundo = _pendiente(una, vigilancia, 7)
    _completar(una, segundo, titulo=False)
    error = _registrar(una, segundo, 409)
    assert error["code"] == "TITULADOS_INSUFICIENTES"
    assert "2 vocales principales con título" in error["detail"]
    # Los suplentes se cuentan aparte
    suplente = _pendiente(una, vigilancia, 9, calidad="Suplente", idPrincipal=primero)
    _completar(una, suplente, titulo=False)
    _registrar(una, suplente)
    # Un título de otra área no cuenta para el mínimo; en una cooperativa cerrada, sí
    _subir(una, segundo, "Titulo", afin="false")
    assert _registrar(una, segundo, 409)["code"] == "TITULADOS_INSUFICIENTES"
    _subir(una, segundo, "Titulo")
    _registrar(una, segundo)


def test_presidir_pide_titulo_afin_en_los_segmentos_1_a_3(una, segmento):
    segmento(1)
    adm = una.organo(principalesEstatuto=9)
    id_ = _pendiente(una, adm, 6)
    _completar(una, id_, titulo=False)
    _registrar(una, id_)
    designar = {
        "dignidad": "Presidente",
        "desde": "2026-04-01",
        "referenciaResolucion": "RES-1",
        "fechaCapacitacion": "2026-03-01",
        "version": 2,
    }
    ruta = f"/miembros/{id_}/dignidades"
    _subir(una, id_, "Titulo", afin="false")
    error = una.post(ruta, 409, **designar)
    assert error["code"] == "REQUISITO_DIGNIDAD" and "afín" in error["detail"]
    _subir(una, id_, "Titulo")
    una.post(ruta, 200, **designar)
    assert _ver(una, id_)["completo"] is True
    # Sin el título queda el cargo, con su aviso
    for documento in _ver(una, id_)["documentos"]:
        if documento["afin"]:
            una.post(
                f"/documentos/{documento['idDocumento']}/anulacion",
                200,
                motivo="Era de otra persona",
                version=1,
            )
    assert _faltan(_ver(una, id_)) == {"TITULO_AFIN"}


# --- Impedimentos declarados y datos propios -------------------------------------------


def test_el_alta_rechaza_un_impedimento_dentro_de_su_ventana(una, segmento):
    segmento(4)
    adm = una.organo()

    def alta(estado: int, **si):
        return _pendiente(una, adm, 6, estado, declaracion=_respuestas("Vocal", **si))

    error = alta(409, CastigoCartera="2024-01-01")
    assert (error["code"], error["detail"]) == (
        "IMPEDIMENTO",
        "No puede registrarse: le castigaron una obligación.",
    )
    alta(422, CastigoCartera="2027-01-01")
    una.miembro(
        adm,
        6,
        "2026-01-10",
        422,
        fechaRegistro=None,
        declaracion={"impedimentos": []},
    )
    assert una.ver()["miembros"] == []
    id_ = alta(201, CastigoCartera="2021-01-01")
    assert _ver(una, id_)["declaracion"]["motivo"] == "Alta"


def test_la_declaracion_posterior_frena_el_registro_y_no_cesa_a_nadie(una, segmento):
    segmento(4)
    adm = una.organo()
    id_ = _pendiente(una, adm, 6)
    _completar(una, id_)
    datos = _declarar(una, id_, Litigio="0001-01-01")
    assert datos["faltantes"] == [
        {"codigo": "IMPEDIMENTO", "detalle": "tiene un litigio con la cooperativa"}
    ]
    assert _registrar(una, id_, 409)["code"] == "IMPEDIMENTO"
    _declarar(una, id_)
    _registrar(una, id_)
    datos = _declarar(una, id_, Proveedor="2026-05-01")
    assert datos["completo"] is False
    consulta = una.ver()
    assert _fila(consulta["miembros"], "idMiembro", id_)["estado"] == "Vigente"
    assert "IMPEDIMENTO_SOBREVINIENTE" in _avisos(consulta)
    assert "EXPEDIENTE_INCOMPLETO" not in _avisos(consulta)
    _declarar(una, id_, "Gerente", 422)


def test_el_personal_no_es_vocal_ni_representante(una, segmento):
    segmento(4)
    adm, asamblea = una.organo(), _representantes(una)
    for organo, cargo in ((adm, "Vocal"), (asamblea, "Representante")):
        error = _pendiente(una, organo, 1, 409, cargo=cargo)
        assert error["detail"] == (
            "No puede registrarse: es personal de la cooperativa."
        )
    gerencia = una.organo("Gerencia")
    _pendiente(una, gerencia, 1, cargo="Gerente", calidad=None)
    # Sin cédula no se puede comprobar: se dice
    alta = una.miembro(adm, 3, "2026-01-10", fechaRegistro=None)
    assert "PERSONAL_NO_COMPROBADO" in _avisos(alta)
    assert _ver(una, alta["miembro"]["idMiembro"])["noComprobado"] == [
        "PERSONAL_COOPERATIVA"
    ]


def test_sin_directorio_no_se_registra_y_se_lee_como_no_comprobado(
    una, directorio, segmento
):
    segmento(4)
    adm = una.organo()
    id_ = _pendiente(una, adm, 6)
    directorio.caido = True
    assert _pendiente(una, adm, 7, 503)["code"] == "DIRECTORIO_NO_DISPONIBLE"
    assert _registrar(una, id_, 503)["code"] == "DIRECTORIO_NO_DISPONIBLE"
    assert "PERSONAL_COOPERATIVA" in _ver(una, id_)["noComprobado"]


def _cartera(motor, cliente: int, dias: int, estado: str = "VENCIDA") -> None:
    vencimiento = (HOY - timedelta(days=dias)).isoformat()
    base._sql(
        motor,
        "INSERT Credito.Credito (IdCredito, IdCliente, IdSubProducto, Estado) "
        f"VALUES ({cliente:d}, {cliente:d}, 1, 'Vencido'); "
        "INSERT Credito.CreditoCuota (IdCredito, Vencimiento, Estado) "
        f"VALUES ({cliente:d}, '{vencimiento}', '{estado}')",
    )


def test_la_mora_impide_segun_el_cargo(una, segmento, monkeypatch):
    segmento(4)
    gracia: dict[str, int | None] = {"dias": 0}
    monkeypatch.setattr(
        vencimientos_cuotas, "_gracia_confirmada", lambda *_: gracia["dias"]
    )
    asamblea, adm = _representantes(una), una.organo()
    _cartera(una.motor, 6, 91)
    _cartera(una.motor, 7, 90)
    _cartera(una.motor, 9, 400, "PAGADA")
    representante: dict[str, Any] = {"cargo": "Representante"}
    error = _pendiente(una, asamblea, 6, 409, **representante)
    assert error["detail"] == (
        "No puede registrarse: mora mayor a 90 días con la cooperativa."
    )
    for cliente in (7, 9):
        _pendiente(una, asamblea, cliente, **representante)
    # Al vocal y al gerente les basta con más de 60 días
    gerencia = una.organo("Gerencia")
    for organo, cargo, calidad in (
        (adm, "Vocal", "Principal"),
        (gerencia, "Gerente", None),
    ):
        error = _pendiente(una, organo, 7, 409, cargo=cargo, calidad=calidad)
        assert error["detail"] == (
            "No puede registrarse: mora mayor a 60 días con la cooperativa."
        )
    _cartera(una.motor, 11, 60)
    _pendiente(una, adm, 11)
    gracia["dias"] = None
    _cartera(una.motor, 10, 200)
    alta = una.miembro(asamblea, 10, "2026-01-10", fechaRegistro=None, **representante)
    assert "MORA_NO_COMPROBADA" in _avisos(alta)
    id_ = alta["miembro"]["idMiembro"]
    assert "MORA_COOPERATIVA" in _ver(una, id_)["noComprobado"]
    _completar(una, id_, "Representante")
    gracia["dias"] = 0
    assert _registrar(una, id_, 409)["code"] == "IMPEDIMENTO"


def test_el_segmento_sin_registrar_pide_20_horas_y_avisa(una, segmento):
    segmento(None)
    adm = una.organo()
    alta = una.miembro(adm, 6, "2026-01-10", fechaRegistro=None)
    assert "SEGMENTO_NO_REGISTRADO" in _avisos(alta)
    id_ = alta["miembro"]["idMiembro"]
    _declarar(una, id_)
    _subir(una, id_, "Capacitacion", horas="20")
    _registrar(una, id_)
    assert _ver(una, id_)["noComprobado"] == ["SEGMENTO_NO_REGISTRADO"]
    assert "SEGMENTO_NO_REGISTRADO" in _avisos(una.ver())


# --- Parentesco ------------------------------------------------------------------------


@pytest.mark.parametrize("sentido", [(6, 7), (7, 6)])
def test_el_conyuge_entre_vocales_exige_su_autorizacion(una, segmento, sentido):
    segmento(4)
    adm = una.organo()
    _casados(una.motor, *sentido)
    primero = _anotar(una, adm, 6)
    alta = una.miembro(adm, 7, "2026-01-10", fechaRegistro=None)
    assert "PARENTESCO_SIN_AUTORIZACION" in _avisos(alta)
    segundo = alta["miembro"]["idMiembro"]
    _completar(una, segundo)
    assert _registrar(una, segundo, 409)["code"] == "PARENTESCO_PROHIBIDO"
    _pariente(
        una,
        segundo,
        primero,
        vinculo="Conyuge",
        grado=None,
        referenciaAutorizacion="RES-SEPS-1",
    )
    _registrar(una, segundo)


@pytest.mark.parametrize(
    ("vinculo", "grado", "estado"),
    [
        ("Consanguinidad", 4, 409),
        ("Afinidad", 2, 409),
        ("Referencia", None, 200),
    ],
)
def test_el_parentesco_de_la_ficha_de_cliente_tambien_cuenta(
    una, segmento, vinculo, grado, estado
):
    segmento(4)
    adm, gerencia = una.organo(), una.organo("Gerencia")
    una.miembro(gerencia, 10, "2026-01-10", cargo="Gerente", calidad=None)
    id_ = _pendiente(una, adm, 7)
    _completar(una, id_)
    base._sql(
        una.motor,
        "INSERT Clientes.ClienteRelacion (IdCliente, IdClienteRelacionado, "
        "TipoRelacion, GradoParentesco, FechaInicio) "
        f"VALUES (10, 7, '{vinculo}', {grado or 'NULL'}, '2020-01-01')",
    )
    _registrar(una, id_, estado)


def test_sin_la_columna_de_grado_el_conyuge_sigue_contando(una, segmento):
    segmento(4)
    adm, gerencia = una.organo(), una.organo("Gerencia")
    una.miembro(gerencia, 10, "2026-01-10", cargo="Gerente", calidad=None)
    id_ = _pendiente(una, adm, 7)
    _completar(una, id_)
    _casados(una.motor, 10, 7)
    tabla = "ALTER TABLE Clientes.ClienteRelacion"
    base._sql(una.motor, f"{tabla} DROP COLUMN GradoParentesco")
    try:
        _registrar(una, id_, 409)
    finally:
        base._sql(una.motor, f"{tabla} ADD GradoParentesco tinyint NULL")


def test_el_conyuge_del_gerente_no_es_vocal_salvo_en_segmento_5(una, segmento):
    segmento(4)
    adm, gerencia = una.organo(), una.organo("Gerencia")
    una.miembro(gerencia, 6, "2026-01-10", cargo="Gerente", calidad=None)
    _casados(una.motor, 7, 6)
    error = _pendiente(una, adm, 7, 409)
    assert error["code"] == "PARENTESCO_PROHIBIDO"
    segmento(5)
    _anotar(una, adm, 7)


def test_el_parentesco_anotado_frena_el_registro_hasta_que_se_anula(una, segmento):
    segmento(4)
    adm, asamblea = una.organo(), _representantes(una)
    representante = _pendiente(una, asamblea, 6, cargo="Representante")
    _completar(una, representante, "Representante")
    _registrar(una, representante)
    vocal = _pendiente(una, adm, 7)
    _completar(una, vocal)
    datos = _pariente(una, vocal, representante)
    [p] = datos["parentescos"]
    assert p == {
        "idParentesco": p["idParentesco"],
        "persona": "Persona6 Entidad1",
        "vinculo": "Consanguinidad",
        "grado": 2,
        "referenciaAutorizacion": None,
        "version": 1,
    }
    assert _faltan(datos) == {"PARENTESCO_PROHIBIDO"}
    assert _registrar(una, vocal, 409)["code"] == "PARENTESCO_PROHIBIDO"
    error = _pariente(una, vocal, representante, 409, grado=3)
    assert error["code"] == "PARENTESCO_DUPLICADO"
    ruta = f"/parentescos/{p['idParentesco']}/anulacion"
    motivo = {"motivo": "Se anotó por error"}
    una.post(ruta, 409, **motivo, version=2)
    assert una.post(ruta, 200, **motivo, version=1)["parentescos"] == []
    una.post(ruta, 409, **motivo, version=2)
    una.post("/parentescos/999999/anulacion", 404, **motivo, version=1)
    # Un quinto grado no impide
    _pariente(una, vocal, representante, grado=5)
    _registrar(una, vocal)


def test_un_parentesco_incoherente_no_se_guarda(una, segmento):
    segmento(4)
    adm, asamblea = una.organo(), _representantes(una)
    a = _pendiente(una, adm, 6)
    b = _pendiente(una, asamblea, 7, cargo="Representante")
    error = _pariente(una, a, b, 422, referenciaAutorizacion="RES-1")
    assert "solo admite el parentesco entre vocales" in error["detail"]
    _pariente(una, a, a, 422)
    _pariente(una, a, b, 422, grado=None)
    _pariente(una, a, b, 422, vinculo="Conviviente")
    _pariente(una, a, b, 422, idIntegrante=1)
    _pariente(una, a, 999999, 404)


def test_los_cargos_de_control_entran_en_el_parentesco(una, segmento):
    segmento(4)
    _anotar(una, una.organo(), 6)
    _casados(una.motor, 6, 7)
    control = una.comite("Control")
    error = una.integra(control, 409, idCliente=7, funcion="AuditorInterno")
    assert error["code"] == "PARENTESCO_PROHIBIDO"
    una.integra(control, idCliente=9, funcion="AuditorInterno")


def test_el_comite_guarda_la_declaracion_y_rechaza_el_impedimento(una, segmento):
    segmento(4)
    una.vocal(6)
    comite = una.comite()
    error = una.integra(
        comite,
        409,
        idCliente=6,
        funcion="Vocal",
        declaracion=_respuestas(tipo="Educacion", ConflictoInteres="2026-01-01"),
    )
    assert (error["code"], error["detail"]) == (
        "IMPEDIMENTO",
        "No puede registrarse: tiene un conflicto de interés.",
    )
    una.integra(
        comite, 422, idCliente=6, funcion="Vocal", declaracion={"impedimentos": []}
    )
    alta = una.integra(comite, idCliente=6, funcion="Vocal", declaracion=None)
    assert "DECLARACION_PENDIENTE" in _avisos(alta)
    id_ = alta["integrante"]["idIntegrante"]
    datos = una.comites()
    assert (
        _fila(datos["integrantes"], "idIntegrante", id_)["expedienteCompleto"] is False
    )
    assert "EXPEDIENTE_INCOMPLETO" in _avisos(datos)
    cuerpo = _respuestas(tipo="Educacion") | {"motivo": "Semestral"}
    r = una.post(f"/integrantes/{id_}/declaraciones", 201, **cuerpo)
    assert r["completo"] is True
    datos = una.comites()
    assert (
        _fila(datos["integrantes"], "idIntegrante", id_)["expedienteCompleto"] is True
    )
    _subir(una, id_, "ActaDirectivos", coleccion="integrantes")
    assert len(_ver(una, id_, "integrantes")["documentos"]) == 1


# --- Archivos --------------------------------------------------------------------------


def test_un_documento_se_valida_se_descarga_y_se_anula(una, _archivos, segmento):
    segmento(4)
    id_ = _pendiente(una, una.organo(), 6)
    rechazos: list[tuple[int, dict[str, Any]]] = [
        (415, {"contenido": b"texto"}),
        (413, {"contenido": b"%PDF-" + bytes(5 << 20)}),
        (422, {"horas": None}),
        (422, {"horas": "0"}),
        (422, {"nivel": "Tercer"}),
        (422, {"fecha": "2027-01-01"}),
        (422, {"fecha": "99999-01-01"}),
        (422, {"clase": "Inventada"}),
    ]
    for estado, campos in rechazos:
        datos: dict[str, Any] = {"clase": "Capacitacion"} | campos
        _subir(una, id_, **datos, estado=estado)
    _subir(una, id_, "Titulo", 422, nivel=None)
    _subir(una, 999999, "Otro", 404)
    assert _archivos.documentos == {}
    _subir(una, id_, "Otro", fecha="0001-01-01")
    [documento] = _subir(una, id_, "Capacitacion")["documentos"][1:]
    ruta = f"/documentos/{documento['idDocumento']}"
    r = una.pedir("GET", f"{ruta}/contenido")
    assert r.status_code == 200 and r.content == PDF
    assert r.headers["Content-Disposition"] == 'attachment; filename="papel.pdf"'
    assert r.headers["Cache-Control"] == "no-store"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    motivo = {"motivo": "Certificado equivocado"}
    una.post(f"{ruta}/anulacion", 409, **motivo, version=2)
    datos = una.post(f"{ruta}/anulacion", 200, **motivo, version=1)
    assert [d["clase"] for d in datos["documentos"]] == ["Otro"]
    assert "CAPACITACION_INSUFICIENTE" in _faltan(datos)
    assert una.pedir("GET", f"{ruta}/contenido").status_code == 404
    # La limpieza conserva lo registrado, aun anulado, y nada más
    claves = [*_archivos.documentos, "suelto"]
    with entidad.en_entidad(entidad.Entidad(1)), una.motor.connect() as conn:
        assert archivos_huerfanos._de_gobierno(conn, claves) == set(
            _archivos.documentos
        )


def test_si_sql_falla_el_archivo_se_borra(una, _archivos, segmento):
    segmento(4)
    id_ = _pendiente(una, una.organo(), 6)
    base._sql(una.motor, "EXEC sp_rename 'Auditoria.EventoPendiente', 'EventoFuera'")
    try:
        r = una.pedir(
            "POST",
            f"/miembros/{id_}/documentos",
            data={"clase": "Otro", "fecha": "2026-01-05"},
            files={"archivo": ("a.pdf", PDF, "application/pdf")},
        )
        assert r.status_code >= 500
        assert r.json()["traceId"] == r.headers["X-Request-Id"]
    finally:
        base._sql(
            una.motor, "EXEC sp_rename 'Auditoria.EventoFuera', 'EventoPendiente'"
        )
    assert _archivos.documentos == {}
    assert _ver(una, id_)["documentos"] == []


# --- Aislamiento, permisos y bitácora --------------------------------------------------


def test_otra_cooperativa_no_ve_ni_toca_el_expediente(una, segmento):
    segmento(4)
    id_ = _pendiente(una, una.organo(), 6)
    [documento] = _subir(una, id_, "Otro")["documentos"]
    otra = Api(una.motor, 2)
    ruta = f"/documentos/{documento['idDocumento']}"
    assert otra.pedir("GET", f"/miembros/{id_}/expediente").status_code == 404
    assert otra.pedir("GET", f"{ruta}/contenido").status_code == 404
    otra.post(f"{ruta}/anulacion", 404, motivo="Desde otra entidad", version=1)
    _declarar(otra, id_, estado=404)
    _subir(otra, id_, "Otro", 404)
    with pytest.raises(DBAPIError):
        base._sql(
            una.motor,
            "INSERT Organizacion.DeclaracionGobierno (IdEntidad, IdMiembro, Fecha, "
            f"Motivo, RegistradoPor) VALUES (1, {id_:d}, '2026-01-01', 'Alta', 1)",
            2,
        )


@pytest.mark.parametrize("rol", ["SUPERVISOR", "AUDITOR", "ASESOR"])
def test_quien_ve_y_quien_escribe_el_expediente(una, segmento, rol):
    segmento(4)
    id_ = _pendiente(una, una.organo(), 6)
    [documento] = _subir(una, id_, "Otro")["documentos"]
    api = Api(una.motor, rol=rol)
    lee = 200 if rol == "AUDITOR" else 403
    assert api.pedir("GET", f"/miembros/{id_}/expediente").status_code == lee
    ruta = f"/documentos/{documento['idDocumento']}"
    assert api.pedir("GET", f"{ruta}/contenido").status_code == lee
    assert api.pedir("GET", "/impedimentos?cargo=Vocal").status_code == 403
    _declarar(api, id_, estado=403)
    _pariente(api, id_, id_, 403)
    api.post(f"{ruta}/anulacion", 403, motivo="Sin permiso alguno", version=1)
    _subir(api, id_, "Otro", 403)
    if rol == "SUPERVISOR":
        [fila] = api.ver()["miembros"]
        assert fila["expedienteCompleto"] is False


def test_las_preguntas_del_alta(una):
    def preguntas(consulta: str):
        return una.pedir("GET", f"/impedimentos{consulta}")

    assert preguntas("?cargo=Vocal").json() == expediente.reglas.codigos("Vocal")
    assert preguntas("?tipoComite=Elecciones").json() == expediente.reglas.codigos(
        tipo_comite="Elecciones"
    )
    assert preguntas("").status_code == 422
    assert preguntas("?cargo=Vocal&tipoComite=Educacion").status_code == 422
    assert preguntas("?cargo=Secretario").status_code == 400


def test_la_bitacora_no_lleva_el_detalle(una, segmento):
    segmento(4)
    adm = una.organo()
    a, b = _pendiente(una, adm, 6), _pendiente(una, adm, 7)
    _declarar(una, a, CastigoCartera="2024-03-03")
    _pariente(una, a, b, referenciaAutorizacion="Dato reservado")
    [documento] = _subir(una, a, "Otro")["documentos"]
    r = una.pedir("GET", f"/documentos/{documento['idDocumento']}/contenido")
    assert r.status_code == 200
    eventos = dict(
        base._filas(
            una.motor, "SELECT CodigoEvento, Contenido FROM Auditoria.EventoPendiente"
        )
    )
    assert {
        "ORG_DECLARACION_REGISTRADA",
        "ORG_PARENTESCO_REGISTRADO",
        "ORG_DOCUMENTO_CARGADO",
        "ORG_DOCUMENTO_DESCARGADO",
    } <= set(eventos)
    todo = "".join(eventos.values())
    for privado in (
        "CastigoCartera",
        "2024-03-03",
        "Dato reservado",
        "Consanguinidad",
        "papel.pdf",
        "Persona6",
    ):
        assert privado not in todo
    descarga = json.loads(eventos["ORG_DOCUMENTO_DESCARGADO"])
    assert descarga["correlacion"] == r.headers["X-Request-Id"]
    assert descarga["cambios"]["despues"]["IdMiembro"] == a


def test_con_el_rol_de_la_aplicacion_funciona_y_no_se_borra(motor, segmento):
    segmento(4)
    api = Api(motor, como=base.APLICACION)
    adm = api.organo()
    a, b = _anotar(api, adm, 6), _pendiente(api, adm, 7)
    [p] = _pariente(api, b, a, grado=5)["parentescos"]
    motivo = {"motivo": "Se anotó por error", "version": 1}
    api.post(f"/parentescos/{p['idParentesco']}/anulacion", 200, **motivo)
    documento = _ver(api, a)["documentos"][0]["idDocumento"]
    api.post(f"/documentos/{documento}/anulacion", 200, **motivo)
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        conn.exec_driver_sql(f"EXECUTE AS USER = '{base.APLICACION}'")
        conn.commit()
        try:
            for tabla in (
                "DocumentoGobierno",
                "DeclaracionGobierno",
                "ImpedimentoGobierno",
                "ParentescoGobierno",
            ):
                with pytest.raises(DBAPIError, match=r"DELETE permission.*\(229\)"):
                    conn.exec_driver_sql(f"DELETE Organizacion.{tabla}")
                conn.rollback()
        finally:
            conn.exec_driver_sql("REVERT")
            conn.commit()


def test_la_migracion_se_repite_y_la_reversa_no_borra_datos(una, segmento):
    segmento(4)
    id_ = _pendiente(una, una.organo(antiguedadMinimaAnios=3), 6)
    _declarar(una, id_)
    cooperativa, eventos = _MIGRACIONES
    with pytest.raises(DBAPIError, match="58299"):
        base._migrar(una.motor, cooperativa, "down")
    for numero in (1, 2):
        base._sql(una.motor, base._VACIAR_EXPEDIENTE, numero)
    with pytest.raises(DBAPIError, match="58300"):
        base._migrar(una.motor, cooperativa, "down")
    base._sql(
        una.motor, "UPDATE Organizacion.OrganoGobierno SET AntiguedadMinimaAnios = NULL"
    )
    for paso in ("down", "down", "up", "up"):
        for ruta in (cooperativa, eventos):
            base._migrar(una.motor, ruta, paso)
    assert _ver(una, id_)["declaracion"] is None


# --- Correcciones de la revisión -------------------------------------------------------


def _ver_fila(api: Api, id_: int) -> dict:
    return _fila(api.ver()["miembros"], "idMiembro", id_)


def _avisos_de(api: Api, id_: int) -> set[str]:
    return {a["codigo"] for a in api.ver()["avisos"] if a["idMiembro"] == id_}


def _gerente(api: Api, organo: int, cliente: int, estado: int = 201):
    return api.miembro(
        organo, cliente, "2026-01-10", estado, cargo="Gerente", calidad=None
    )


def _elecciones(api: Api) -> int:
    return api.comite("Elecciones", aniosPeriodo=2)


def _electo(api: Api, comite: int, cliente: int, estado: int = 201, **otros):
    return api.integra(comite, estado, idCliente=cliente, funcion="Socio", **otros)


@contextmanager
def _otra_ficha(motor, de: int, en: int):
    """El cliente `en` pasa a ser la ficha con RUC del cliente `de`."""
    [(cedula,)] = base._filas(
        motor, f"SELECT Identificacion FROM Clientes.Cliente WHERE IdCliente={de:d}"
    )
    [(antes,)] = base._filas(
        motor, f"SELECT Identificacion FROM Clientes.Cliente WHERE IdCliente={en:d}"
    )
    ruta = "UPDATE Clientes.Cliente SET Identificacion='{}' WHERE IdCliente={}"
    base._sql(motor, ruta.format(f"{cedula}001", int(en)))
    try:
        yield
    finally:
        base._sql(motor, ruta.format(antes, int(en)))


def test_elecciones_no_admite_al_conyuge_de_un_directivo_ni_del_personal(una, segmento):
    segmento(4)
    _anotar(una, una.organo(), 6)
    _gerente(una, una.organo("Gerencia"), 9)
    elecciones = _elecciones(una)
    # De un vocal, del gerente y de una empleada (cliente 1 por su RUC)
    for pareja, cliente in ((6, 7), (9, 10), (1, 11)):
        _casados(una.motor, pareja, cliente)
        error = _electo(una, elecciones, cliente, 409)
        assert error["code"] == "PARENTESCO_PROHIBIDO"
    declarado = _respuestas(tipo="Elecciones", ConyugeDeDirectivo=None)
    error = _electo(una, elecciones, 12, 409, declaracion=declarado)
    assert error["code"] == "IMPEDIMENTO"
    # Una relación terminada ya no cuenta
    _casados(una.motor, 6, 13)
    base._sql(
        una.motor,
        "UPDATE Clientes.ClienteRelacion SET FechaFin='2026-01-01', "
        "FinalizadoEn=SYSUTCDATETIME() WHERE IdClienteRelacionado=13",
    )
    _electo(una, elecciones, 13)


def test_el_conyuge_anotado_despues_tambien_veta_en_elecciones(una, segmento):
    segmento(4)
    vocal = _anotar(una, una.organo(), 6)
    alta = _electo(una, _elecciones(una), 7)
    id_ = alta["integrante"]["idIntegrante"]
    cuerpo = {"idMiembro": vocal, "vinculo": "Conviviente"}
    datos = una.post(f"/integrantes/{id_}/parentescos", 201, **cuerpo)
    assert "PARENTESCO_PROHIBIDO" in _faltan(datos)
    consulta = una.comites()
    assert "IMPEDIMENTO_SOBREVINIENTE" in _avisos(consulta)


def test_gerencia_y_auditoria_interna_no_se_juntan_con_el_consejo(una, segmento):
    segmento(4)
    adm, asamblea = una.organo(), _representantes(una)
    gerencia = una.organo("Gerencia")
    _gerente(una, gerencia, 6)
    control = una.comite("Control")
    _anotar(una, adm, 9)
    error = una.integra(control, 409, idCliente=9, funcion="AuditorInterno")
    assert error["detail"] == ("No puede registrarse: ejerce de vocal o representante.")
    una.integra(control, idCliente=7, funcion="AuditorInterno")
    for cliente in (6, 7):
        for organo, cargo in ((adm, "Vocal"), (asamblea, "Representante")):
            error = _pendiente(una, organo, cliente, 409, cargo=cargo)
            assert error["code"] == "IMPEDIMENTO" and "en funciones" in error["detail"]
    otra = una.organo("ConsejoVigilancia")
    assert _gerente(una, otra, 9, 422)["code"]
    _anotar(una, adm, 10)
    base._sql(
        una.motor,
        "DELETE Organizacion.DocumentoGobierno WHERE IdMiembro IN "
        "(SELECT IdMiembro FROM Organizacion.MiembroGobierno WHERE IdCliente=6)",
    )
    base._sql(
        una.motor,
        "UPDATE Organizacion.MiembroGobierno SET FechaCese='2026-02-01', "
        "CausaCese='Renuncia' WHERE IdCliente=6",
    )
    assert _gerente(una, gerencia, 10, 409)["code"] == "IMPEDIMENTO"


def test_la_relacion_de_proveedor_se_cuenta_hacia_atras_desde_la_eleccion(
    una, segmento
):
    segmento(4)
    adm = una.organo()

    def alta(cliente: int, hecho: str, estado: int):
        declaracion = _respuestas("Vocal", Proveedor=hecho)
        return _pendiente(una, adm, cliente, estado, declaracion=declaracion)

    # Elección del 10/01/2026: cuentan los dos años anteriores a ella, no a hoy
    assert alta(6, "2024-06-01", 409)["code"] == "IMPEDIMENTO"
    alta(7, "2024-01-10", 201)


def test_la_deuda_en_firme_no_caduca_y_el_parentesco_no_pide_fecha(una, segmento):
    segmento(4)
    asamblea = _representantes(una)

    def alta(estado: int, **si):
        declaracion = _respuestas("Representante", **si)
        return _pendiente(
            una, asamblea, 6, estado, cargo="Representante", declaracion=declaracion
        )

    _anotar(una, una.organo(), 9)
    error = alta(409, ParienteEmpleado=None)
    assert error["detail"] == (
        "No puede registrarse: es pariente de un empleado de la cooperativa."
    )
    vocal = _pendiente(una, una.organo("ConsejoVigilancia"), 7)
    error = _declarar(una, vocal, DeudaFirme="2000-01-01")
    assert error["faltantes"][0]["codigo"] == "IMPEDIMENTO"


def test_el_curso_vale_entre_tres_anios_antes_del_registro_y_el_registro(una, segmento):
    segmento(4)
    id_ = _pendiente(una, una.organo(), 6)
    _declarar(una, id_)
    for fecha in ("2026-02-02", "2023-01-31"):
        _subir(una, id_, "Capacitacion", fecha=fecha)
    error = _registrar(una, id_, 409)
    assert "(constan 0)" in error["detail"]
    _subir(una, id_, "Capacitacion", fecha="2023-02-01")
    _registrar(una, id_)


def test_en_una_cooperativa_cerrada_vale_cualquier_titulo(una, segmento, monkeypatch):
    segmento(1)
    monkeypatch.setattr(expediente, "_cerrada", lambda conn: True)
    vigilancia = una.organo("ConsejoVigilancia", principalesEstatuto=3)
    for cliente in (6, 7):
        id_ = _pendiente(una, vigilancia, cliente)
        _completar(una, id_, titulo=False)
        _subir(una, id_, "Titulo", afin="false")
        _registrar(una, id_)


def test_los_suplentes_se_cuentan_por_principal(una, segmento):
    segmento(5)
    vigilancia = una.organo("ConsejoVigilancia", principalesEstatuto=3)
    principal = _anotar(una, vigilancia, 6)
    otro = _anotar(una, vigilancia, 7)
    suplente: dict[str, Any] = {"calidad": "Suplente"}
    primero = _pendiente(una, vigilancia, 9, idPrincipal=principal, **suplente)
    _completar(una, primero, titulo=False)
    _registrar(una, primero)
    segmento(1)
    # Un segundo suplente del mismo principal no ocupa otro puesto
    segundo = _pendiente(una, vigilancia, 10, idPrincipal=principal, **suplente)
    _completar(una, segundo, titulo=False)
    _registrar(una, segundo)
    tercero = _pendiente(una, vigilancia, 11, idPrincipal=otro, **suplente)
    _completar(una, tercero, titulo=False)
    assert _registrar(una, tercero, 409)["code"] == "TITULADOS_INSUFICIENTES"


def test_el_reemplazo_del_vencido_no_lo_cuenta(una, segmento):
    segmento(5)
    vigilancia = una.organo("ConsejoVigilancia", principalesEstatuto=3)
    viejos = [
        una.miembro(vigilancia, c, "2022-01-10")["miembro"]["idMiembro"] for c in (6, 9)
    ]
    # El entrante es cónyuge de quien reemplaza: ese ya no cuenta para el parentesco
    _casados(una.motor, 6, 7)
    segmento(1)
    nuevo = _pendiente(una, vigilancia, 7, idMiembroOrigen=viejos[0])
    _completar(una, nuevo, titulo=False)
    _registrar(una, nuevo)


@pytest.mark.parametrize("cargo", ["Vocal", "Representante"])
def test_el_pariente_directivo_se_admite_pendiente_y_se_anota(una, segmento, cargo):
    segmento(4)
    adm, asamblea = una.organo(), _representantes(una)
    pariente = _anotar(una, adm, 9)
    organo = adm if cargo == "Vocal" else asamblea
    declaracion = _respuestas(cargo, ParienteDirectivo=None)
    fechado = una.miembro(
        organo,
        6,
        "2026-01-10",
        409,
        cargo=cargo,
        declaracion=declaracion,
    )
    assert "registrar el parentesco" in fechado["detail"]
    alta = una.miembro(
        organo,
        6,
        "2026-01-10",
        fechaRegistro=None,
        cargo=cargo,
        declaracion=declaracion,
    )
    assert "PARENTESCO_SIN_REGISTRAR" in _avisos(alta)
    id_ = alta["miembro"]["idMiembro"]
    for clase in ("Capacitacion", "Titulo"):
        _subir(una, id_, clase)
    assert "PARENTESCO_SIN_REGISTRAR" in _faltan(_ver(una, id_))
    assert "registrar el parentesco" in _registrar(una, id_, 409)["detail"]
    # Ni un quinto grado ni un pariente sin cargo bastan
    _pariente(una, id_, pariente, grado=5)
    sin_cargo = _pendiente(una, adm, 11)
    _pariente(una, id_, sin_cargo, vinculo="Conyuge", grado=None)
    assert "PARENTESCO_SIN_REGISTRAR" in _faltan(_ver(una, id_))
    assert "registrar el parentesco" in _registrar(una, id_, 409)["detail"]
    cercano: dict[str, Any] = {"vinculo": "Afinidad", "grado": 2}
    if cargo == "Vocal":
        _pariente(una, id_, pariente, referenciaAutorizacion="RES-1", **cercano)
    else:
        _pariente(una, id_, pariente, **cercano)
        assert _registrar(una, id_, 409)["code"] == "PARENTESCO_PROHIBIDO"
        # El pariente deja el cargo: se levanta con una declaración nueva
        cese = {"fechaCese": "2026-06-01", "causa": "Renuncia", "version": 2}
        una.post(f"/miembros/{pariente}/cese", 200, **cese)
        _declarar(una, id_, cargo)
    _registrar(una, id_)


def test_en_control_el_pariente_directivo_impide(una, segmento):
    segmento(4)
    control = una.comite("Control")
    declaracion = _respuestas(tipo="Control", ParienteDirectivo=None)
    error = una.integra(
        control, 409, idCliente=6, funcion="AuditorInterno", declaracion=declaracion
    )
    assert error["code"] == "IMPEDIMENTO"


def test_la_mora_se_mira_en_todas_las_fichas(una, segmento, monkeypatch):
    segmento(4)
    monkeypatch.setattr(vencimientos_cuotas, "_gracia_confirmada", lambda *_: 0)
    _cartera(una.motor, 20, 61)
    with _otra_ficha(una.motor, 6, 20):
        error = _pendiente(una, una.organo(), 6, 409)
    assert "mora mayor a 60 días" in error["detail"]


def test_lo_no_comprobado_avisa_y_no_completa(una, segmento, monkeypatch):
    segmento(4)
    monkeypatch.setattr(vencimientos_cuotas, "_gracia_confirmada", lambda *_: None)
    _cartera(una.motor, 6, 200)
    id_ = _pendiente(una, una.organo(), 6)
    _completar(una, id_)
    r = _registrar(una, id_)
    assert "MORA_NO_COMPROBADA" in _avisos(r)
    assert _ver(una, id_)["completo"] is False
    assert _ver_fila(una, id_)["expedienteCompleto"] is False


def test_dos_cargos_de_control_casados_se_enlazan_por_cedula(una, segmento):
    segmento(4)
    _casados(una.motor, 1, 8)
    control = una.comite("Control")
    una.integra(control, idUsuario=101, funcion="AuditorInterno")
    error = una.integra(control, 409, idUsuario=106, funcion="ResponsableLavado")
    assert error["code"] == "PARENTESCO_PROHIBIDO"


def test_quien_asume_o_vuelve_con_impedimento_solo_recibe_aviso(una, segmento):
    segmento(4)
    adm = una.organo()
    titular = _anotar(una, adm, 6)
    suplente = _pendiente(una, adm, 7, calidad="Suplente", idPrincipal=titular)
    _completar(una, suplente)
    _registrar(una, suplente)
    _declarar(una, suplente, CondenaPendiente="2026-05-01")
    _declarar(una, titular, CondenaPendiente="2026-05-01")
    cese = {"fechaCese": "2026-06-01", "causa": "Renuncia", "version": 2}
    r = una.post(f"/miembros/{titular}/cese", 200, **cese)
    asume = r["asume"]
    assert "IMPEDIMENTO_SOBREVINIENTE" in _avisos(r)
    r = una.post(
        f"/miembros/{asume['idMiembro']}/anulacion",
        200,
        motivo="Registrado por error",
        version=asume["version"],
    )
    # Vuelven el titular y su suplencia: de los dos se avisa
    avisados = {
        a["idMiembro"]
        for a in r["avisos"]
        if a["codigo"] == "IMPEDIMENTO_SOBREVINIENTE"
    }
    assert avisados == {titular, suplente}


def test_para_registrar_vale_la_declaracion_de_los_ultimos_seis_meses(una, segmento):
    segmento(4)
    id_ = _pendiente(una, una.organo(), 6)
    _completar(una, id_)
    cambiar = "UPDATE Organizacion.DeclaracionGobierno SET Fecha='{}'"
    base._sql(una.motor, cambiar.format("2026-06-29"))
    assert _faltan(_ver(una, id_)) == {"DECLARACION_VENCIDA"}
    assert "6 meses" in _registrar(una, id_, 409)["detail"]
    base._sql(una.motor, cambiar.format("2026-06-30"))
    _registrar(una, id_)


def test_el_impedimento_es_de_la_persona_hasta_que_lo_niegue(una, segmento):
    segmento(4)
    adm, asamblea = una.organo(), _representantes(una)
    vocal = _anotar(una, adm, 6)
    _declarar(una, vocal, Litigio="2026-06-01")
    representante: dict[str, Any] = {"cargo": "Representante"}
    error = _pendiente(una, asamblea, 6, 409, declaracion=None, **representante)
    assert error["code"] == "IMPEDIMENTO"
    _declarar(una, vocal)
    _pendiente(una, asamblea, 6, **representante)


def test_el_litigio_posterior_marca_al_representante_no_al_vocal(una, segmento):
    segmento(4)
    adm, asamblea = una.organo(), _representantes(una)
    vocal = _anotar(una, adm, 6)
    representante = _pendiente(una, asamblea, 7, cargo="Representante")
    _completar(una, representante, "Representante")
    _registrar(una, representante)
    _declarar(una, vocal, Litigio="2026-06-01")
    _declarar(una, representante, "Representante", Litigio="2026-06-01")
    assert "IMPEDIMENTO_SOBREVINIENTE" not in _avisos_de(una, vocal)
    assert "IMPEDIMENTO_SOBREVINIENTE" in _avisos_de(una, representante)


def test_al_vocal_provisional_no_se_le_piden_papeles_de_eleccion(una, segmento):
    segmento(1)
    adm = una.organo(principalesEstatuto=9)
    titular = _anotar(una, adm, 6)
    cese = {"fechaCese": "2026-03-01", "causa": "Renuncia", "version": 2}
    una.post(f"/miembros/{titular}/cese", 200, **cese)
    id_ = _pendiente(una, adm, 7, idMiembroOrigen=titular)
    detalles = {f["detalle"] for f in _ver(una, id_)["faltantes"]}
    assert "acta de designación de directivos" in detalles
    assert not {"convocatoria", "acta de elección"} & detalles


def test_de_un_dia_pasado_no_se_afirma_nada_del_expediente(una, segmento):
    segmento(4)
    id_ = una.miembro(una.organo(), 6, "2026-03-10")["miembro"]["idMiembro"]
    base._sql(una.motor, base._VACIAR_EXPEDIENTE)
    assert "EXPEDIENTE_INCOMPLETO" in _avisos(una.ver())
    antes = una.ver("2026-12-01")
    assert _fila(antes["miembros"], "idMiembro", id_)["expedienteCompleto"] is None
    assert not _avisos(antes) & {"EXPEDIENTE_INCOMPLETO", "TITULADOS_INSUFICIENTES"}
    del_dia = _avisos(una.comites("2026-12-01"))
    assert not del_dia & {"EXPEDIENTE_INCOMPLETO", "IMPEDIMENTO_SOBREVINIENTE"}


def test_la_bitacora_dice_de_quien_y_no_por_que(una, segmento, eventos_auditados):
    segmento(4)
    adm = una.organo()
    id_ = _pendiente(una, adm, 6)
    eventos_auditados.clear()
    r = una.pedir("GET", f"/miembros/{id_}/expediente")
    assert r.headers["Cache-Control"] == "no-store"
    [evento] = eventos_auditados
    assert evento.id_registro == f"miembros:{id_}"
    eventos_auditados.clear()
    declaracion = _respuestas("Vocal", CondenaPendiente="2026-05-01")
    _pendiente(una, adm, 7, 409, declaracion=declaracion)
    _casados(una.motor, 1, 9)
    _gerente(una, una.organo("Gerencia"), 1)
    _pendiente(una, adm, 9, 409)
    motivos = [
        e.descripcion.rsplit("motivo=", 1)[1]
        for e in eventos_auditados
        if e.resultado == "Fallido"
    ]
    assert motivos == ["EXPEDIENTE_NO_ADMITIDO"] * 2
    eventos = dict(
        base._filas(
            una.motor, "SELECT CodigoEvento, Contenido FROM Auditoria.EventoPendiente"
        )
    )
    assert '"idDeclaracion"' in eventos["ORG_MIEMBRO_CREADO"]


def test_anular_el_parentesco_de_una_fila_anulada_responde(una, segmento):
    segmento(4)
    adm = una.organo()
    a, b = _pendiente(una, adm, 6), _pendiente(una, adm, 7)
    [p] = _pariente(una, a, b)["parentescos"]
    una.post(f"/miembros/{a}/anulacion", 200, motivo="Registrado por error", version=1)
    ruta = f"/parentescos/{p['idParentesco']}/anulacion"
    datos = una.post(ruta, 200, motivo="Registrado por error", version=1)
    assert datos["parentescos"] == [] and datos["codigosImpedimento"]


def test_la_descarga_comprueba_la_integridad(una, segmento):
    segmento(4)
    id_ = _pendiente(una, una.organo(), 6)
    [documento] = _subir(una, id_, "Otro")["documentos"]
    base._sql(una.motor, "UPDATE Organizacion.DocumentoGobierno SET HashSha256=0x00")
    r = una.pedir("GET", f"/documentos/{documento['idDocumento']}/contenido")
    assert r.status_code == 503
    assert r.json()["code"] == "ALMACENAMIENTO_NO_DISPONIBLE"


def test_dos_escrituras_a_la_vez_no_duplican(una, segmento, monkeypatch):
    segmento(4)
    adm = una.organo()
    a, b = _pendiente(una, adm, 6), _pendiente(una, adm, 7)
    juntas, original = Barrier(2), expediente._sujeto

    def leer(*args):
        # Sin bloqueo llegarían las dos con la misma lectura
        with suppress(BrokenBarrierError):
            juntas.wait(timeout=3)
        return original(*args)

    monkeypatch.setattr(expediente, "_sujeto", leer)
    cuerpo = {"idMiembro": b, "vinculo": "Consanguinidad", "grado": 2}

    def anotar(_):
        return una.pedir("POST", f"/miembros/{a}/parentescos", json=cuerpo).status_code

    with ThreadPoolExecutor(2) as hilos:
        assert sorted(hilos.map(anotar, range(2))) == [201, 409]


def test_miles_de_personas_caben_en_las_consultas(motor, directorio):
    muchos = set(range(1, 2501))
    with entidad.en_entidad(entidad.Entidad(1)), motor.connect() as conn:
        identidades, disponible = comites._identidades(conn, muchos, set(muchos))
        assert disponible and len(identidades) == 5000
        assert expediente._familia(conn, muchos, HOY) == []
        assert expediente._mora(conn, muchos, HOY) == {}
        assert muchos <= expediente._fichas(conn, muchos)
        assert gobierno._nombres(conn, muchos)
        lotes = list(gobierno._en_lotes(muchos))
        assert max(map(len, lotes)) < 1000
        assert sum(len(socios.desde_de(conn, lote)) for lote in lotes) > 0


def test_un_no_posterior_no_borra_un_hecho_con_plazo(una, segmento):
    segmento(4)
    adm, asamblea = una.organo(), _representantes(una)
    vocal = _pendiente(una, adm, 6)
    _completar(una, vocal)
    _declarar(una, vocal, DestituidoCooperativa="2026-06-01")
    _declarar(una, vocal)
    assert _registrar(una, vocal, 409)["code"] == "IMPEDIMENTO"
    # Repetir el "Sí" con una fecha ya vencida tampoco
    _declarar(una, vocal, DestituidoCooperativa="2015-06-01")
    assert _registrar(una, vocal, 409)["code"] == "IMPEDIMENTO"
    # Desde otro cargo, con todo "No"
    representante: dict[str, Any] = {"cargo": "Representante"}
    error = _pendiente(una, asamblea, 6, 409, **representante)
    assert error["code"] == "IMPEDIMENTO"
    # Anulado el registro equivocado, sus declaraciones no cuentan
    una.post(f"/miembros/{vocal}/anulacion", 200, motivo="Sí equivocado", version=1)
    _pendiente(una, asamblea, 6, **representante)


def test_quien_salio_y_volvio_cuenta_desde_el_ultimo_ingreso(una, segmento):
    segmento(4)
    id_ = _pendiente(una, una.organo(), 6)
    _completar(una, id_)
    assert "ANTIGUEDAD_INSUFICIENTE" not in _faltan(_ver(una, id_))
    cuenta = "UPDATE Cuentas.Cuenta SET Estado='{}' WHERE IdCliente=6"
    base._sql(una.motor, cuenta.format("Cerrada"))
    base._sql(
        una.motor,
        "INSERT Cuentas.Cuenta (IdCliente, IdSubProducto, Estado, FechaActivacion) "
        "VALUES (6, 1, 'Activa', '2025-06-01')",
    )
    try:
        assert "ANTIGUEDAD_INSUFICIENTE" in _faltan(_ver(una, id_))
    finally:
        base._sql(
            una.motor,
            "DELETE Cuentas.Cuenta WHERE IdCliente=6 AND FechaActivacion='2025-06-01'",
        )
        base._sql(una.motor, cuenta.format("Activa"))


def test_al_cesar_sin_directorio_se_dice_que_no_se_comprobo(una, directorio, segmento):
    segmento(4)
    adm = una.organo()
    titular = _anotar(una, adm, 6)
    suplente = _pendiente(una, adm, 7, calidad="Suplente", idPrincipal=titular)
    _completar(una, suplente)
    _registrar(una, suplente)
    directorio.caido = True
    cese = {"fechaCese": "2026-06-01", "causa": "Renuncia", "version": 2}
    r = una.post(f"/miembros/{titular}/cese", 200, **cese)
    assert "IMPEDIMENTO_NO_COMPROBADO" in _avisos(r)
