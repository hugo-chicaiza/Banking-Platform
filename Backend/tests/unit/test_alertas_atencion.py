"""NOT-I04.2 (#849) · Tomar, atender y reasignar una alerta, su historial y sus avisos.
Los bloqueos, el aislamiento y el historial inmutable van en
tests/integration/test_alertas_negocio_sql.py.
"""

import json
from datetime import timedelta
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from app.core.security import operador
from app.modules.notificaciones import alertas_negocio as alertas
from app.modules.notificaciones import eventos, service
from app.modules.notificaciones.alertas_atencion import ReasignarEntrada
from app.modules.organizacion import organigrama
from tests.unit import test_alertas_negocio as base
from tests.unit.test_alertas_negocio import (
    ADMIN,
    AHORA,
    BAJA,
    CAJERO,
    CARGO,
    CARGO_VACIO,
    CARGO_VENCIDO,
    HOY,
    OTRA,
    URL,
    _activar,
    _entrar,
    _filas,
    _sql,
)

# Fixtures compartidos
motor, api, con_alertas = base.motor, base.api, base.con_alertas

# Alertas de `con_alertas`: 1 del CAJERO, 2 del CARGO (lo ocupa el CAJERO), 3 de un cargo
# vacío, 4 de OTRA y 5 de otra cooperativa
SUYA, DEL_CARGO, SIN_NADIE, DE_OTRA, AJENA = 1, 2, 3, 4, 5


@pytest.fixture(autouse=True)
def _datos(con_alertas):
    pass


def _pedir(api, id_: int, accion: str, traza: str = "traza-849", **cuerpo: Any):
    return api.post(
        f"{URL}/alertas-negocio/{id_}/{accion}",
        json={"version": 1} | cuerpo,
        headers={"X-Request-Id": traza},
    )


def _ok(respuesta) -> Any:
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()


def _rechazo(respuesta) -> tuple[int, str]:
    cuerpo = respuesta.json()
    assert cuerpo["traceId"] == respuesta.headers["X-Request-Id"]
    return respuesta.status_code, cuerpo["code"]


def _estado(motor, id_: int) -> tuple[Any, ...]:
    return _filas(
        motor,
        "SELECT Estado, Cerrada, Version, IdUsuarioResponsable, IdCargoResponsable "
        f"FROM Notificaciones.AlertaNegocio WHERE IdAlerta = {id_}",
    )[0]


def _historial(motor) -> list[tuple[Any, ...]]:
    return _filas(
        motor,
        "SELECT IdAlerta, Accion, IdUsuario, Comentario, TraceId "
        "FROM Notificaciones.AlertaNegocioHistorial ORDER BY IdHistorial",
    )


def _avisos(motor) -> list[tuple[Any, ...]]:
    return _filas(
        motor,
        "SELECT IdUsuario, Evento, Texto FROM Notificaciones.Envio ORDER BY IdEnvio",
    )


def _auditados(motor) -> list[dict[str, Any]]:
    filas = _filas(
        motor, "SELECT CodigoEvento, Contenido FROM Auditoria.EventoPendiente"
    )
    assert {codigo for codigo, _ in filas} <= {"NOT_ALERTA_NEGOCIO_ACTUALIZADA"}
    return [json.loads(contenido) for _, contenido in filas]


# --- Tomar y atender ---------------------------------------------------------------


def test_el_responsable_la_toma_y_la_atiende(api, motor):
    _entrar(CAJERO, "CAJERO")
    tomada = _ok(_pedir(api, SUYA, "tomar"))
    assert (tomada["estado"], tomada["version"]) == ("EnAtencion", 2)
    assert tomada["acciones"] == ["atender"]
    atendida = _ok(
        _pedir(api, SUYA, "atender", version=2, comentario="  Se corrigió.\nListo ")
    )
    # La condición sigue vigente: atendida, pero sin cerrar
    assert (atendida["estado"], atendida["vigente"]) == ("Atendida", True)
    assert atendida["acciones"] == []
    assert [
        (h["accion"], h["nombreUsuario"], h["comentario"], h["responsableNuevo"])
        for h in atendida["historial"]
    ] == [
        ("Tomada", "Persona 3", None, None),
        ("Atendida", "Persona 3", "Se corrigió.\nListo", None),
    ]
    assert _estado(motor, SUYA) == ("Atendida", 0, 3, CAJERO, None)
    assert [h[4] for h in _historial(motor)] == ["traza-849", "traza-849"]


def test_atender_sin_tomar_y_cerrar_si_ya_no_esta_vigente(api, motor):
    _sql(motor, "UPDATE Notificaciones.AlertaNegocio SET Vigente = 0")
    _entrar(CAJERO, "CAJERO")
    _ok(_pedir(api, DEL_CARGO, "atender", comentario="Hecho"))
    assert _estado(motor, DEL_CARGO)[:2] == ("Atendida", 1)


def test_queda_auditada_sin_el_comentario(api, motor):
    _entrar(CAJERO, "CAJERO")
    _ok(_pedir(api, SUYA, "atender", comentario="Texto libre"))
    (evento,) = _auditados(motor)
    assert (evento["idObjetivo"], evento["correlacion"]) == ("1", "traza-849")
    # El relevo busca el usuario interno con el sujeto
    assert (evento["sujeto"], evento["resultado"]) == ("user_prueba", "Exitoso")
    assert evento["codigo"] == "NOT_ALERTA_NEGOCIO_ACTUALIZADA"
    assert evento["tablaAfectada"] == "Notificaciones.AlertaNegocio"
    assert evento["cambios"]["antes"]["Estado"] == "Pendiente"
    assert evento["cambios"]["despues"]["Estado"] == "Atendida"
    assert "Texto libre" not in json.dumps(evento, ensure_ascii=False)


def test_cualquiera_de_los_dos_ocupantes_del_cargo(api, motor):
    _sql(
        motor,
        "INSERT INTO Organizacion.Ocupacion (IdCargo, UsuarioID, Desde) VALUES (?, ?, ?)",
        CARGO,
        OTRA,
        str(HOY),
    )
    _entrar(CAJERO, "CAJERO")
    _ok(_pedir(api, DEL_CARGO, "tomar"))
    _entrar(OTRA, "ASESOR")
    # La segunda persona no la vuelve a tomar, pero sí la atiende
    assert _rechazo(_pedir(api, DEL_CARGO, "tomar", version=2)) == (
        409,
        "ALERTA_YA_EN_ATENCION",
    )
    _ok(_pedir(api, DEL_CARGO, "atender", version=2, comentario="Hecho"))
    assert [h[1:3] for h in _historial(motor)] == [
        ("Tomada", CAJERO),
        ("Atendida", OTRA),
    ]


# REQ asvs 8.2.2
@pytest.mark.parametrize("accion", ["tomar", "atender"])
@pytest.mark.parametrize(
    "rol,id_,esperado",
    [
        ("ADMIN", SUYA, (403, "NO_ES_RESPONSABLE")),
        ("SUPERVISOR", SIN_NADIE, (403, "NO_ES_RESPONSABLE")),
        ("ADMIN", AJENA, (404, "ALERTA_NO_ENCONTRADA")),
        ("ADMIN", 999, (404, "ALERTA_NO_ENCONTRADA")),
        ("ASESOR", SUYA, (404, "ALERTA_NO_ENCONTRADA")),
    ],
)
def test_solo_su_responsable_la_atiende(api, motor, accion, rol, id_, esperado):
    _entrar(ADMIN, rol)
    cuerpo = {"comentario": "Hecho"} if accion == "atender" else {}
    assert _rechazo(_pedir(api, id_, accion, **cuerpo)) == esperado
    assert _historial(motor) == [] and _auditados(motor) == []


@pytest.mark.parametrize(
    "comentario",
    [
        None,
        "",
        "  \n ",
        "x" * 501,
        "\U0001f600" * 251,
        "a\x00b",
        "a\tb",
        "\u200b \u200b",
    ],
)
def test_el_comentario_es_obligatorio_y_limpio(api, motor, comentario):
    _entrar(CAJERO, "CAJERO")
    respuesta = _pedir(api, SUYA, "atender", comentario=comentario)
    assert respuesta.status_code in (400, 422)
    assert _estado(motor, SUYA)[0] == "Pendiente"


def test_un_campo_de_mas_no_se_acepta(api, motor):
    _entrar(CAJERO, "CAJERO")
    assert _pedir(api, SUYA, "tomar", estado="Atendida").status_code in (400, 422)
    assert _estado(motor, SUYA)[0] == "Pendiente"


@pytest.mark.parametrize("version", ["1", 1.0, True])
def test_la_version_es_un_entero(api, motor, version):
    _entrar(CAJERO, "CAJERO")
    assert _pedir(api, SUYA, "tomar", version=version).status_code == 400
    assert _estado(motor, SUYA)[0] == "Pendiente"


@pytest.mark.parametrize("campo", ["idUsuarioResponsable", "idCargoResponsable"])
@pytest.mark.parametrize("valor", ["1", 1.0, True])
def test_el_responsable_es_un_entero(campo, valor):
    with pytest.raises(ValidationError):
        ReasignarEntrada.model_validate({"version": 1, campo: valor})
    assert ReasignarEntrada.model_validate({"version": 1, campo: 1})


def test_con_una_version_vieja_responde_409(api, motor):
    _entrar(CAJERO, "CAJERO")
    _ok(_pedir(api, SUYA, "tomar"))
    assert _rechazo(_pedir(api, SUYA, "atender", comentario="Hecho")) == (
        409,
        "ALERTA_DESACTUALIZADA",
    )
    assert len(_historial(motor)) == len(_auditados(motor)) == 1


def test_una_atendida_no_admite_mas_cambios(api, motor):
    _entrar(CAJERO, "SUPERVISOR")
    _ok(_pedir(api, SUYA, "atender", comentario="Hecho"))
    cerrada = (409, "ALERTA_YA_ATENDIDA")
    otra_vez = {"version": 2, "comentario": "Otra vez"}
    assert _rechazo(_pedir(api, SUYA, "tomar", version=2)) == cerrada
    assert _rechazo(_pedir(api, SUYA, "atender", **otra_vez)) == cerrada
    cambio = _pedir(api, SUYA, "reasignar", idUsuarioResponsable=OTRA, version=2)
    assert _rechazo(cambio) == cerrada


@pytest.mark.parametrize(
    "rol,accion,cuerpo,motivo",
    [
        ("ADMIN", "tomar", {}, "NO_ES_RESPONSABLE"),
        ("ASESOR", "atender", {"comentario": "Hecho"}, "ALERTA_NO_ENCONTRADA"),
        ("ADMIN", "reasignar", {"idUsuarioResponsable": 4}, "USUARIO_NO_DISPONIBLE"),
    ],
)
def test_un_rechazo_queda_auditado(api, monkeypatch, rol, accion, cuerpo, motivo):
    registrados: list[Any] = []
    monkeypatch.setattr(operador.audit, "registrar", registrados.append)
    _entrar(ADMIN, rol)
    assert _rechazo(_pedir(api, SUYA, accion, **cuerpo))[1] == motivo
    # El acceso denegado puede dejar además su propio evento
    (evento,) = [r for r in registrados if r.accion == "NOT_ALERTA_NEGOCIO_ACTUALIZADA"]
    assert (evento.resultado, evento.id_registro) == ("Fallido", str(SUYA))
    assert motivo in evento.descripcion


def test_sin_los_nombres_el_cambio_guardado_se_confirma_igual(api, motor, monkeypatch):
    def caida(*_a):
        raise OperationalError("SELECT", {}, Exception("detalle interno"))

    monkeypatch.setattr(organigrama, "nombres_de", caida)
    _entrar(CAJERO, "CAJERO")
    atendida = _ok(_pedir(api, SUYA, "atender", comentario="Hecho"))
    assert (atendida["estado"], atendida["nombreResponsable"]) == ("Atendida", None)
    assert _estado(motor, SUYA)[0] == "Atendida"


# --- Reasignar ---------------------------------------------------------------------


def test_reasignar_vuelve_a_pendiente_y_avisa_al_nuevo(api, motor):
    _sql(motor, "UPDATE Notificaciones.AlertaNegocio SET Estado = 'EnAtencion'")
    _entrar(ADMIN, "SUPERVISOR")
    cambiada = _ok(
        _pedir(api, SUYA, "reasignar", idCargoResponsable=CARGO, comentario="Turno")
    )
    assert (cambiada["estado"], cambiada["nombreResponsable"]) == (
        "Pendiente",
        "Jefatura 10",
    )
    assert cambiada["acciones"] == ["reasignar"]
    (paso,) = cambiada["historial"]
    assert (paso["responsableAnterior"], paso["responsableNuevo"]) == (
        "Persona 3",
        "Jefatura 10",
    )
    ((usuario, evento, texto),) = _avisos(motor)
    assert (usuario, evento) == (CAJERO, "ALERTA_NEGOCIO_REASIGNADA")
    assert texto == (
        "Se le asignó la alerta número 1: Cuenta con saldo negativo. "
        "Revísela en Alertas de gestión."
    )


def test_la_cuenta_del_sistema_no_puede_ser_responsable(api, motor):
    _sql(
        motor,
        "INSERT INTO Organizacion.Usuarios (UsuarioID, KeyUsuario, Estado) "
        "VALUES (50, 'sys', 'Activo')",
    )
    _entrar(ADMIN, "ADMIN")
    assert _rechazo(_pedir(api, SUYA, "reasignar", idUsuarioResponsable=50)) == (
        422,
        "USUARIO_NO_DISPONIBLE",
    )


def test_ida_y_vuelta_avisa_cada_vez(api, motor):
    _entrar(ADMIN, "ADMIN")
    for version, destino in enumerate((OTRA, CAJERO, OTRA), start=1):
        _ok(
            _pedir(
                api, SUYA, "reasignar", version=version, idUsuarioResponsable=destino
            )
        )
    assert [a[0] for a in _avisos(motor)] == [OTRA, CAJERO, OTRA]


def test_quien_se_la_asigna_a_si_mismo_no_se_avisa(api, motor):
    _entrar(ADMIN, "ADMIN")
    propia = _ok(_pedir(api, SUYA, "reasignar", idUsuarioResponsable=ADMIN))
    assert propia["acciones"] == ["tomar", "atender", "reasignar"]
    assert _avisos(motor) == []
    _ok(_pedir(api, SUYA, "tomar", version=2))


@pytest.mark.parametrize(
    "destino,esperado",
    [
        ({"idUsuarioResponsable": BAJA}, (422, "USUARIO_NO_DISPONIBLE")),
        # 99 es de otra cooperativa: igual que si no existiera
        ({"idUsuarioResponsable": 99}, (422, "USUARIO_NO_DISPONIBLE")),
        ({"idUsuarioResponsable": 500}, (422, "USUARIO_NO_DISPONIBLE")),
        ({"idCargoResponsable": CARGO_VACIO}, (422, "CARGO_SIN_OCUPANTE")),
        ({"idCargoResponsable": CARGO_VENCIDO}, (422, "CARGO_SIN_OCUPANTE")),
        ({"idUsuarioResponsable": CAJERO}, (409, "MISMO_RESPONSABLE")),
    ],
)
def test_no_se_reasigna_a_quien_no_puede_recibirla(api, motor, destino, esperado):
    _entrar(ADMIN, "ADMIN")
    assert _rechazo(_pedir(api, SUYA, "reasignar", **destino)) == esperado
    assert _estado(motor, SUYA) == ("Pendiente", 0, 1, CAJERO, None)
    assert _historial(motor) == [] and _avisos(motor) == []


@pytest.mark.parametrize(
    "destino", [{}, {"idUsuarioResponsable": OTRA, "idCargoResponsable": CARGO}]
)
def test_reasignar_exige_un_solo_responsable(api, destino):
    _entrar(ADMIN, "ADMIN")
    assert _pedir(api, SUYA, "reasignar", **destino).status_code in (400, 422)


@pytest.mark.parametrize("destino", [OTRA, 500])
def test_sin_el_rol_no_se_reasigna_ni_se_sabe_quien_existe(api, motor, destino):
    _entrar(CAJERO, "CAJERO")
    propia = _pedir(api, SUYA, "reasignar", idUsuarioResponsable=destino)
    assert _rechazo(propia) == (403, "SIN_PERMISO")
    ajena = _pedir(api, DE_OTRA, "reasignar", idUsuarioResponsable=destino)
    assert _rechazo(ajena) == (404, "ALERTA_NO_ENCONTRADA")
    assert _historial(motor) == []


def test_si_el_aviso_no_se_guarda_no_se_reasigna(api, motor, monkeypatch):
    def caido(*_a):
        raise RuntimeError("sin aviso")

    monkeypatch.setattr(service, "encolar_nuevo", caido)
    _entrar(ADMIN, "ADMIN")
    fallo = _pedir(api, SUYA, "reasignar", idUsuarioResponsable=OTRA)
    assert _rechazo(fallo) == (500, "ERROR_INTERNO")
    assert _estado(motor, SUYA) == ("Pendiente", 0, 1, CAJERO, None)
    assert _historial(motor) == [] and _auditados(motor) == []


# --- Aviso al crear ----------------------------------------------------------------


def _cuentas(motor, cantidad: int) -> None:
    # Las de `con_alertas` ya no se observan: así no cuentan como cambios
    _sql(motor, "UPDATE Notificaciones.AlertaNegocio SET Vigente = 0")
    for id_ in range(100, 100 + cantidad):
        _sql(motor, "INSERT INTO Cuentas.Cuenta (IdCuenta, Saldo) VALUES (?, -1)", id_)


def test_cuarenta_alertas_dan_un_aviso_por_persona(motor):
    _sql(
        motor,
        "INSERT INTO Organizacion.Ocupacion (IdCargo, UsuarioID, Desde) VALUES (?, ?, ?)",
        CARGO,
        OTRA,
        str(HOY),
    )
    _activar(motor, "SALDO_NEGATIVO", usuario=None, cargo=CARGO)
    _cuentas(motor, 40)
    assert alertas.ejecutar(AHORA).modificados == 40
    texto = (
        "Se generaron 40 alertas: Cuenta con saldo negativo. "
        "Revíselas en Alertas de gestión."
    )
    assert _avisos(motor) == [
        (OTRA, "ALERTA_NEGOCIO_CREADA", texto),
        (CAJERO, "ALERTA_NEGOCIO_CREADA", texto),
    ]
    # Sin alertas nuevas no se avisa otra vez
    alertas.ejecutar(AHORA + timedelta(hours=2))
    assert len(_avisos(motor)) == 2


def test_una_sola_alerta_lleva_su_numero(motor):
    _activar(motor, "SALDO_NEGATIVO")
    _cuentas(motor, 1)
    alertas.ejecutar(AHORA)
    ((_, _, texto),) = _avisos(motor)
    assert texto == (
        "Se generó la alerta número 6: Cuenta con saldo negativo. "
        "Revísela en Alertas de gestión."
    )
    assert _filas(motor, "SELECT Categoria, ViasMinimas FROM Notificaciones.Envio") == [
        ("INFORMATIVO", 1)
    ]


def test_si_la_regla_cambia_entre_medias_espera_a_la_proxima(motor, monkeypatch):
    _activar(motor, "SALDO_NEGATIVO")
    _cuentas(motor, 1)
    original = alertas.destinatarios

    def cambia(conn, usuario, cargo):
        _sql(motor, "UPDATE Notificaciones.ReglaNegocio SET Version = Version + 1")
        return original(conn, usuario, cargo)

    monkeypatch.setattr(alertas, "destinatarios", cambia)
    conteo = alertas.ejecutar(AHORA)
    assert (conteo.procesados, conteo.errores) == (0, 0)
    assert _avisos(motor) == []
    monkeypatch.setattr(alertas, "destinatarios", original)
    assert alertas.ejecutar(AHORA + timedelta(minutes=5)).modificados == 1


def test_si_el_aviso_no_se_guarda_la_alerta_tampoco(motor, monkeypatch):
    _activar(motor, "SALDO_NEGATIVO")
    _cuentas(motor, 1)

    def caido(*_a):
        raise RuntimeError("sin aviso")

    with monkeypatch.context() as m:
        m.setattr(eventos, "alertas_negocio_creadas", caido)
        assert alertas.ejecutar(AHORA).errores == 1
    consulta = "SELECT COUNT(*) FROM Notificaciones.AlertaNegocio WHERE IdAlerta > 5"
    assert _filas(motor, consulta) == [(0,)]
    assert alertas.ejecutar(AHORA + timedelta(minutes=5)).modificados == 1


# --- Consulta ----------------------------------------------------------------------


def _pendientes(api) -> int:
    return _ok(api.get(f"{URL}/alertas-negocio/pendientes"))["total"]


def test_el_contador_baja_al_atender(api):
    _entrar(CAJERO, "CAJERO")
    assert _pendientes(api) == 2
    _ok(_pedir(api, SUYA, "tomar"))
    assert _pendientes(api) == 2
    _ok(_pedir(api, SUYA, "atender", version=2, comentario="Hecho"))
    assert _pendientes(api) == 1
    # Supervisión cuenta las suyas, no todas las que ve
    _entrar(ADMIN, "SUPERVISOR")
    assert _pendientes(api) == 0
    _entrar(OTRA, "ADMIN")
    assert _pendientes(api) == 1


def test_abiertas_y_mias_para_un_supervisor_con_cargo(api):
    _entrar(CAJERO, "SUPERVISOR")
    _ok(_pedir(api, SUYA, "atender", comentario="Hecho"))

    def ids(**filtros: Any) -> list[int]:
        pagina = _ok(api.get(f"{URL}/alertas-negocio", params=filtros))
        return [i["idAlerta"] for i in pagina["items"]]

    assert ids() == [4, 3, 2, 1]
    assert ids(abiertas=True) == [4, 3, 2]
    assert ids(mias=True) == [2, 1]
    assert ids(abiertas=True, mias=True) == [2]


def test_descripciones_sin_el_numero_completo_ni_el_socio(api, motor):
    _sql(motor, "INSERT INTO Cuentas.Cuenta (IdCuenta, Saldo) VALUES (1, -10)")
    _sql(motor, "INSERT INTO Boveda.Boveda (IdBoveda) VALUES (1)")
    _sql(motor, "INSERT INTO Caja.CajaFisica (IdCajaFisica) VALUES (7)")
    # De otra cooperativa: no se describe
    _sql(motor, "INSERT INTO Boveda.Boveda (IdEntidad, IdBoveda) VALUES (2, 2)")
    for id_, referencia in ((3, "CAJA:7"), (4, "NOVEDAD:9")):
        _sql(
            motor,
            "UPDATE Notificaciones.AlertaNegocio SET Referencia = ? WHERE IdAlerta = ?",
            referencia,
            id_,
        )
    _entrar(ADMIN, "ADMIN")
    respuesta = api.get(f"{URL}/alertas-negocio")
    assert [i["descripcion"] for i in _ok(respuesta)["items"]] == [
        "Diferencia de cajero n.º 9",
        "Caja CAJ-1, agencia 001",
        "Bóveda BOV-1, agencia 001",
        "Cuenta terminada en 5678",
    ]
    assert "4010000012345678" not in respuesta.text


def test_los_nombres_se_leen_en_una_sola_consulta(api, monkeypatch):
    veces: list[Any] = []
    original = organigrama.nombres_de

    def contar(*args: Any) -> Any:
        veces.append(args[1:])
        return original(*args)

    monkeypatch.setattr(organigrama, "nombres_de", contar)
    _entrar(ADMIN, "ADMIN")
    pagina = _ok(api.get(f"{URL}/alertas-negocio"))
    assert [i["nombreResponsable"] for i in pagina["items"]] == [
        "Persona 2",
        "Jefatura 11",
        "Jefatura 10",
        "Persona 3",
    ]
    assert veces == [({OTRA, CAJERO}, {CARGO, CARGO_VACIO})]


def test_buscar_responsables(api, motor):
    def buscar(q: str) -> list[dict[str, Any]]:
        return _ok(api.get(f"{URL}/alertas-negocio/responsables", params={"q": q}))

    _entrar(CAJERO, "CAJERO")
    assert api.get(f"{URL}/alertas-negocio/responsables").status_code == 403
    _entrar(ADMIN, "SUPERVISOR")
    # Ni la persona de baja, ni los cargos vacíos o vencidos, ni otra cooperativa
    assert buscar("") == [
        {"tipo": "cargo", "id": CARGO, "nombre": "Jefatura 10"},
        {"tipo": "usuario", "id": ADMIN, "nombre": "Persona 1"},
        {"tipo": "usuario", "id": OTRA, "nombre": "Persona 2"},
        {"tipo": "usuario", "id": CAJERO, "nombre": "Persona 3"},
    ]
    assert [r["id"] for r in buscar(" persona 2 ")] == [OTRA]
    # Un comodín se busca como texto
    for comodin in ("%", "_", "[a-z]", "\\"):
        assert buscar(comodin) == []
    for id_ in range(200, 230):
        _sql(
            motor,
            "INSERT INTO Organizacion.Usuarios (UsuarioID, KeyUsuario, Nombres, "
            "Apellidos, Estado) VALUES (?, ?, 'Extra', ?, 'Activo')",
            id_,
            f"user_{id_}",
            str(id_),
        )
    assert len(buscar("extra")) == 20
