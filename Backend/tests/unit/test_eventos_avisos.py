"""NOT-I03.1 · Avisos de los hechos del negocio: textos, despacho tras confirmar, contacto
reemplazado y enganches. El SQL se prueba en tests/integration/test_eventos_avisos_sql.py.
"""

from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool, QueuePool

from app.core.config.logs import trace_id_actual
from app.core.database import db, entidad, tras_confirmar
from app.core.trazabilidad import SIN_TRAZA, en_traza
from app.modules.aprobaciones.registro import Objetivo
from app.modules.atm import cambio_pin_service
from app.modules.auditoria import alertas
from app.modules.clientes import aprobacion_documentos
from app.modules.clientes import service as clientes
from app.modules.cuentas.schemas import CupoEfectivo
from app.modules.notificaciones import eventos, repository, service
from app.modules.notificaciones.plantillas import EVENTOS, Contexto, valores
from app.modules.organizacion import repository as organizacion

CUENTA = "4010000012345678"
AHORA = datetime(2026, 12, 30, 9, 5)
_MOVIMIENTO = {
    "IdCliente": 11,
    "NumeroCuenta": CUENTA,
    "NombreProducto": "Ahorro a la vista",
    "TipoTransaccion": "Deposito",
    "Nombre": "Depósito en efectivo",
    "TipoOperacion": "Normal",
    "NumeroComprobante": "DEP-000123",
    "RegistroUnico": "ABCDEF123456",
    "TipoMovimiento": "C",
    "Monto": Decimal("50.00"),
    "FechaHoraSistema": datetime(2026, 12, 28, 10, 15),
}


@pytest.fixture
def guardados(monkeypatch):
    """Avisos que se insertarían y trabajos que quedarían programados."""
    lista = SimpleNamespace(avisos=[], programados=[], existentes=set())
    monkeypatch.setattr(service, "remitente", lambda _c: "Cooperativa de prueba")

    def encolar(_conn, aviso, _firma=None):
        lista.avisos.append(aviso)
        return len(lista.avisos)

    monkeypatch.setattr(service, "encolar_nuevo", encolar)
    monkeypatch.setattr(repository, "existe", lambda _c, c: c in lista.existentes)
    monkeypatch.setattr(
        tras_confirmar, "programar", lambda _c, _k, f: lista.programados.append(f)
    )
    with entidad.en_entidad(entidad.Entidad(1)):
        yield lista


def _conn_movimiento(**cambios):
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one.return_value = (
        _MOVIMIENTO | cambios
    )
    return conn


def test_el_movimiento_dice_lo_necesario_y_oculta_la_cuenta(guardados):
    eventos.movimiento(_conn_movimiento(), 9)
    (aviso,) = guardados.avisos
    assert (aviso.clave, aviso.evento, aviso.categoria, aviso.id_cliente) == (
        "MOV:9",
        "MOVIMIENTO_CREDITO",
        "OPERACION",
        11,
    )
    assert aviso.vias == 2
    for dato in ("$50.00", "terminada en 5678", "28/12/2026 a las 10:15", "DEP-000123"):
        assert dato in aviso.texto
    assert aviso.texto.startswith("Transacción exitosa. Depósito en efectivo: se ")
    assert CUENTA not in aviso.texto + aviso.asunto
    assert aviso.texto.endswith(
        "Si no reconoce esta operación, comuníquese de inmediato con "
        "Cooperativa de prueba."
    )
    assert len(guardados.programados) == 1


@pytest.mark.parametrize(
    "cambios,evento",
    [
        ({"TipoMovimiento": "D"}, "MOVIMIENTO_DEBITO"),
        ({"TipoOperacion": "Reverso"}, "MOVIMIENTO_REVERSO"),
    ],
)
def test_debito_y_reverso(guardados, cambios, evento):
    eventos.movimiento(_conn_movimiento(**cambios), 9)
    (aviso,) = guardados.avisos
    assert aviso.evento == evento
    assert aviso.texto.startswith("Transacción exitosa. ")


def test_un_rechazo_no_dice_transaccion_exitosa(guardados):
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.one_or_none.return_value = (
        _MOVIMIENTO
    )
    eventos.rechazo(conn, 9)
    (aviso,) = guardados.avisos
    assert aviso.texto.startswith("Se rechazó la operación")
    assert "exitosa" not in aviso.texto


@pytest.mark.parametrize(
    "avisar,texto",
    [
        (
            lambda c: eventos.pin_cambiado(c, 9, "PIN:1"),
            "se cambió la clave de su tarjeta terminada en 4444.",
        ),
        (
            lambda c: eventos.autorizado(c, 11, 7, alta=True),
            "se agregó una persona autorizada en su cuenta terminada en 4444.",
        ),
        (
            lambda c: eventos.autorizado(c, 11, 7, alta=False),
            "se retiró una persona autorizada en su cuenta terminada en 4444.",
        ),
    ],
)
def test_un_cambio_de_seguridad_dice_fecha_y_hora(guardados, avisar, texto):
    def ejecutar(sql, _parametros=None):
        leido = MagicMock()
        es_hora = "SA Pacific Standard Time" in str(sql)
        leido.scalar_one.return_value = AHORA if es_hora else CUENTA[:-4] + "4444"
        leido.one.return_value = SimpleNamespace(
            IdCliente=11, NumeroEnmascarado="411111******4444"
        )
        return leido

    conn = MagicMock()
    conn.execute.side_effect = ejecutar
    avisar(conn)
    (aviso,) = guardados.avisos
    assert aviso.texto.startswith(f"El 30/12/2026 a las 09:05 {texto} ")


def _cupo(**cambios):
    return CupoEfectivo(
        id_canal=1,
        origen="Personalizado",
        cupo_diario=Decimal(300),
        cupo_mensual=Decimal(3000),
        monto_max_transaccion=Decimal(100),
        max_transacciones_dia=5,
        fecha_vigencia=None,
        consumido_hoy=Decimal(0),
        consumido_mes=Decimal(0),
    ).model_copy(update=cambios)


_CON_FECHA = {"fecha_vigencia": date(2027, 1, 31)}
_EN_LA_CUENTA = "para Cajero automático en su cuenta terminada en 5678."


@pytest.mark.parametrize(
    "antes,despues,texto",
    [
        (
            {},
            {"cupo_diario": Decimal(2000)},
            f"se cambió el límite diario de $300.00 a $2,000.00 {_EN_LA_CUENTA}",
        ),
        (
            {},
            {
                "monto_max_transaccion": Decimal("150.50"),
                "cupo_mensual": Decimal(2500),
                "max_transacciones_dia": 8,
                **_CON_FECHA,
            },
            (
                "se cambiaron el límite por operación de $100.00 a $150.50, el límite mensual "
                "de $3,000.00 a $2,500.00 y el número de operaciones al día de 5 a 8 "
                f"{_EN_LA_CUENTA} Vigente hasta el 31/01/2027."
            ),
        ),
        (
            {},
            _CON_FECHA,
            (
                f"se cambió la vigencia de los límites {_EN_LA_CUENTA} "
                "Vigente hasta el 31/01/2027."
            ),
        ),
        (
            _CON_FECHA,
            {},
            f"se cambió la vigencia de los límites {_EN_LA_CUENTA}",
        ),
    ],
)
def test_el_cambio_de_cupo_nombra_solo_lo_que_cambia(guardados, antes, despues, texto):
    datos, hora = MagicMock(), MagicMock()
    datos.one.return_value = SimpleNamespace(
        IdCliente=11,
        NumeroCuenta=CUENTA,
        NombreCanal="Cajero automático",
        IdHistorial=7,
    )
    hora.scalar_one.return_value = AHORA
    conn = MagicMock()
    conn.execute.side_effect = [datos, hora]
    eventos.cupo_cambiado(conn, 501, 1, _cupo(**antes), _cupo(**despues))
    (aviso,) = guardados.avisos
    assert (aviso.clave, aviso.evento, aviso.categoria, aviso.id_cliente) == (
        "CUPO:7",
        "CUPO_CAMBIADO",
        "SEGURIDAD",
        11,
    )
    assert EVENTOS[aviso.evento].categoria == aviso.categoria
    assert aviso.texto == (
        f"El 30/12/2026 a las 09:05 {texto} Si no reconoce este cambio, comuníquese de "
        "inmediato con Cooperativa de prueba."
    )


def test_un_cupo_que_queda_igual_no_avisa(guardados):
    conn = MagicMock()
    # Ni el origen ni lo consumido son un límite
    igual = _cupo(origen="Producto", consumido_hoy=Decimal(20))
    eventos.cupo_cambiado(conn, 501, 1, _cupo(), igual)
    assert not guardados.avisos and not guardados.programados
    conn.execute.assert_not_called()


def test_un_movimiento_trae_los_datos_que_exige_su_plantilla(guardados):
    """K-CAN-27: con una plantilla aprobada, no faltan datos para usarla."""
    eventos.movimiento(_conn_movimiento(), 9)
    (aviso,) = guardados.avisos
    datos = valores(aviso, Contexto("Ana", "Coop", None))
    assert all(datos[v] for v in EVENTOS[aviso.evento].exigidas)
    assert (datos["monto"], datos["referencia"]) == ("50,00 dólares", "DEP-000123")
    assert datos["fecha"] == "28/12/2026 a las 10:15"
    assert CUENTA not in str(datos)


def test_si_el_aviso_no_se_guarda_la_operacion_falla(guardados, monkeypatch):
    def caido(*_):
        raise RuntimeError("sin aviso")

    monkeypatch.setattr(service, "encolar_nuevo", caido)
    with pytest.raises(RuntimeError, match="sin aviso"):
        eventos.movimiento(_conn_movimiento(), 9)
    assert not guardados.programados


def test_un_vencimiento_ya_avisado_se_omite(guardados):
    guardados.existentes.add("DOC:5:20261101")
    eventos.documento_vencido(MagicMock(), 11, 5, date(2026, 11, 1))
    assert not guardados.avisos and not guardados.programados
    eventos.documento_vencido(MagicMock(), 11, 6, date(2026, 11, 1))
    (aviso,) = guardados.avisos
    assert aviso.categoria == "INFORMATIVO" and "01/11/2026" in aviso.texto


def _conn_datos(anterior):
    conn = MagicMock()
    ultimo, hora, fila = MagicMock(), MagicMock(), MagicMock()
    ultimo.scalar_one.return_value = 40
    hora.scalar_one.return_value = AHORA
    fila.one.return_value = SimpleNamespace(IdHistorial=40, ValorAnterior=anterior)
    conn.execute.side_effect = [ultimo, hora, fila]
    return conn


def test_cambio_de_correo_avisa_al_vigente_y_al_anterior(guardados, monkeypatch):
    vinculos = []
    monkeypatch.setattr(
        service, "vincular_contacto_anterior", lambda _c, e, h: vinculos.append((e, h))
    )
    eventos.datos_cambiados(_conn_datos("viejo@example.com"), 11, ["email"])
    assert [a.clave for a in guardados.avisos] == ["DATOS:40", "DATOS:40:ANTERIOR"]
    assert vinculos == [(2, 40)]
    for aviso in guardados.avisos:
        assert aviso.categoria == "SEGURIDAD"
        assert "correo electrónico" in aviso.texto and "@" not in aviso.texto
        assert aviso.texto.startswith("El 30/12/2026 a las 09:05 se actualizaron ")


@pytest.mark.parametrize("anterior", [None, "", "x@anonimizado.invalid"])
def test_sin_contacto_anterior_solo_va_un_aviso(guardados, anterior):
    eventos.datos_cambiados(_conn_datos(anterior), 11, ["email"])
    assert [a.clave for a in guardados.avisos] == ["DATOS:40"]


def test_contactos_reemplazados():
    assert set(service.contactos_anteriores("Email", "a@example.com")) == {"CORREO"}
    movil = service.contactos_anteriores("TelefonoCelular", "0991234567")
    assert set(movil) == {"SMS", "WHATSAPP"}
    assert service.contactos_anteriores("TelefonoCelular", "0000000000") == {}
    assert service.contactos_anteriores("Nombres", "Ana") == {}


@pytest.mark.parametrize(
    "historial,esperado",
    [
        ((11, "Email", "viejo@example.com"), {"CORREO", "APP"}),
        # Historial de otro cliente, sin historial o sin valor: nunca el contacto nuevo
        ((22, "Email", "ajeno@example.com"), set()),
        ((None, "", None), set()),
        ((11, "Email", ""), set()),
    ],
)
def test_el_aviso_anterior_no_usa_el_contacto_vigente(monkeypatch, historial, esperado):
    vigente = {
        "Email": "nuevo@example.com",
        "TelefonoCelular": "0991234567",
        "EmailVerificado": False,
    }
    monkeypatch.setattr(repository, "contacto_cliente", lambda *_: vigente)
    monkeypatch.setattr(repository, "contacto_anterior", lambda *_: historial)
    envio = {"IdEnvio": 1, "IdCliente": 11, "Categoria": "SEGURIDAD"}
    contactos = service._contactos(MagicMock(), envio)
    assert set(contactos) == esperado
    assert "nuevo@example.com" not in [c.destino for c in contactos.values()]


# --- Despacho tras confirmar ---------------------------------------------------------


def _esperar() -> None:
    tras_confirmar._ejecutor().shutdown(wait=True)
    tras_confirmar._ejecutor.cache_clear()


@pytest.mark.parametrize("pool", [NullPool, QueuePool])
def test_lo_programado_corre_al_devolver_la_conexion_una_sola_vez(pool):
    motor = create_engine("sqlite://", poolclass=pool)
    tras_confirmar.instalar(motor)
    hechos: list[int] = []

    def falla() -> None:
        raise ValueError("uno falla")

    with motor.connect() as conn:
        conn.exec_driver_sql("SELECT 1")
        tras_confirmar.programar(conn, "a", falla)
        for _ in range(3):
            tras_confirmar.programar(conn, "b", lambda: hechos.append(1))
        conn.commit()
        assert not hechos
    _esperar()
    assert hechos == [1]
    with motor.connect() as conn:
        assert "tras_confirmar" not in conn.info
    _esperar()
    assert hechos == [1]
    motor.dispose()


def test_el_trabajo_y_su_error_conservan_el_trace_id(monkeypatch):
    motor = create_engine("sqlite://", poolclass=NullPool)
    tras_confirmar.instalar(motor)
    vistos: list[str] = []
    errores: list[str] = []
    repetido = Event()
    monkeypatch.setattr(
        tras_confirmar.logger, "error", lambda *_: errores.append(trace_id_actual.get())
    )

    def otra_vez() -> None:
        vistos.append(trace_id_actual.get())
        repetido.set()

    def falla() -> None:
        vistos.append(trace_id_actual.get())
        # Lo que se vuelve a entregar sigue siendo de la misma petición
        tras_confirmar.entregar("otra vez", otra_vez)
        raise ValueError("el envío falla")

    conn = motor.connect()
    with en_traza("peticion-1"):
        tras_confirmar.programar(conn, "a", falla)
    conn.close()  # la petición ya terminó
    assert repetido.wait(5)
    _esperar()
    motor.dispose()

    assert vistos == ["peticion-1", "peticion-1"]
    assert errores == ["peticion-1"]


def test_sin_peticion_el_trabajo_abre_su_propia_traza():
    motor = create_engine("sqlite://", poolclass=NullPool)
    tras_confirmar.instalar(motor)
    vistos: list[str] = []
    with motor.connect() as conn:
        tras_confirmar.programar(
            conn, "a", lambda: vistos.append(trace_id_actual.get())
        )
    _esperar()
    motor.dispose()

    assert len(vistos) == 1
    assert vistos[0] != SIN_TRAZA


def test_una_conexion_invalidada_tambien_queda_limpia():
    motor = create_engine("sqlite://", poolclass=QueuePool)
    tras_confirmar.instalar(motor)
    with motor.connect() as conn:
        info = conn.info
        tras_confirmar.programar(conn, "a", lambda: None)
        conn.invalidate()
    _esperar()
    assert "tras_confirmar" not in info
    motor.dispose()


def test_el_motor_de_la_aplicacion_entrega_lo_programado(monkeypatch):
    """Sin esto ningún aviso saldría: la tarea que los recoge nace inactiva."""
    monkeypatch.setattr(
        db, "create_engine", lambda *_, **__: create_engine("sqlite://")
    )
    monkeypatch.setattr(db, "instalar_contexto", lambda _m: None)
    motor = db.get_engine.__wrapped__("cooperativa")
    hechos: list[int] = []
    with motor.connect() as conn:
        tras_confirmar.programar(conn, "a", lambda: hechos.append(1))
    _esperar()
    assert hechos == [1]
    motor.dispose()


def test_lo_que_espera_turno_no_se_repite_y_lo_empezado_si():
    empezado, seguir, hechos = Event(), Event(), []

    def lento() -> None:
        hechos.append(1)
        empezado.set()
        assert seguir.wait(5)

    tras_confirmar.entregar("a", lento)
    assert empezado.wait(5)
    tras_confirmar.entregar("otro", lambda: seguir.wait(5))  # ocupa el segundo hilo
    for _ in range(5):
        tras_confirmar.entregar("a", lambda: hechos.append(2))
    seguir.set()
    _esperar()
    assert hechos == [1, 2]


def test_un_error_sql_al_leer_la_cooperativa_no_se_oculta(monkeypatch):
    def interbloqueo(_conn):
        raise OperationalError("SELECT", {}, Exception("1205"))

    monkeypatch.setattr(organizacion, "obtener_entidad", interbloqueo)
    with pytest.raises(OperationalError):
        service.remitente(MagicMock())


def test_sin_perfil_de_la_cooperativa_el_aviso_tiene_remitente(monkeypatch):
    monkeypatch.setattr(organizacion, "obtener_entidad", lambda _c: None)
    assert service.remitente(MagicMock())


def test_cambiar_el_documento_principal_avisa(monkeypatch):
    pasos: list[object] = []
    monkeypatch.setattr(
        aprobacion_documentos.documentos,
        "aplicar_principal",
        lambda *_: pasos.append("aplicado"),
    )
    monkeypatch.setattr(
        eventos,
        "datos_cambiados",
        lambda _c, cliente, campos: pasos.append((cliente, campos)),
    )
    aprobacion_documentos.Principal().aplicar(
        MagicMock(),
        Objetivo("Cliente", "10", None),
        {
            "documento": 3,
            "cambio": {"version": "0" * 16, "motivo": "Documento renovado"},
            "actor": 1,
            "ip": "192.0.2.10",
        },
        "user_x",
        5,
    )
    assert pasos == ["aplicado", (10, {"identificacion", "tipo_documento"})]


# --- Enganches -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "cambios,avisa", [({"nombres": "Ana"}, True), ({"estado": "Activo"}, False)]
)
def test_la_edicion_avisa_antes_de_confirmar_y_el_estado_no(
    monkeypatch, cambios, avisa
):
    orden: list[str] = []
    conn = MagicMock()
    conn.commit.side_effect = lambda: orden.append("commit")
    monkeypatch.setattr(clientes, "repository", MagicMock())
    clientes.repository.CAMPOS_EDICION_CLIENTE = {}
    monkeypatch.setattr(clientes, "obtener_cliente", lambda *_: "cliente")
    monkeypatch.setattr(
        clientes.eventos, "datos_cambiados", lambda *_: orden.append("aviso")
    )
    actual = MagicMock(id_cliente=11)
    actual.model_dump.return_value = {"nombres": "Eva", "estado": "Inactivo"}
    clientes._guardar_cambios_cliente(
        conn, actual, cambios, modificado_por=1, direccion_ip="x", motivo="m"
    )
    assert orden == (["aviso", "commit"] if avisa else ["commit"])


@pytest.mark.parametrize("ya_aplicado", [False, True])
def test_el_cambio_de_pin_en_cajero_avisa_al_aplicarlo(monkeypatch, ya_aplicado):
    orden: list[str] = []
    coop, seg = MagicMock(), MagicMock()
    coop.commit.side_effect = lambda: orden.append("commit")

    @contextmanager
    def conexiones():
        yield coop, seg

    motor = MagicMock()
    repo = MagicMock()
    repo.identificar_operacion.return_value = 7
    primera = ["marca"] if ya_aplicado else [None, "marca"]
    repo.leer_marcador.side_effect = [*primera, "marca"]  # la relectura
    op = {"Estado": "PIN_CONFIRMADO", "RequiereActivacion": False, "IdOperacion": "abc"}
    pin = {"requiere_cambio": True}
    monkeypatch.setattr(cambio_pin_service, "get_engine", lambda _db: motor)
    monkeypatch.setattr(cambio_pin_service, "sesion_sql_acotada", MagicMock())
    monkeypatch.setattr(cambio_pin_service, "repo", repo)
    monkeypatch.setattr(cambio_pin_service, "_conexiones", conexiones)
    monkeypatch.setattr(cambio_pin_service, "_leer_bloqueado", lambda *_: (op, pin))
    monkeypatch.setattr(cambio_pin_service, "_validar_evidencia", lambda *_: None)
    monkeypatch.setattr(
        cambio_pin_service.service,
        "validar_tarjeta",
        lambda *_: {"estado_tarjeta": "Activa", "tipo_tarjeta": "Debito"},
    )
    monkeypatch.setattr(
        cambio_pin_service.eventos,
        "pin_cambiado",
        lambda _c, tarjeta, clave: orden.append(f"{tarjeta} {clave}"),
    )
    # La segunda lectura de la operación no interesa aquí
    with pytest.raises(cambio_pin_service.RecuperacionNoConfirmada):
        cambio_pin_service.recuperar_cambio_pin("abc")
    assert orden == (["commit"] if ya_aplicado else ["7 PIN:abc", "commit"])


def test_las_alertas_van_solo_a_los_administradores(monkeypatch):
    seguridad = MagicMock()
    consultas = MagicMock()
    consultas.all.return_value = [(3, "Intentos fallidos")]
    afectados = MagicMock()
    afectados.all.return_value = [
        (3, "ACCESO_DENEGADO", 9, 4, datetime(2026, 12, 29, 15, 5))
    ]
    usuarios = [(1, "ADMIN"), (2, "ADMINISTRATIVO"), (3, "CAJERO, ADMIN"), (4, None)]
    seguridad.execute.side_effect = [consultas, afectados, usuarios]
    cooperativa = MagicMock()

    class Motor:
        def __init__(self, conn):
            self.conn = conn

        @contextmanager
        def connect(self):
            yield self.conn

        begin = connect

    monkeypatch.setattr(
        alertas,
        "get_engine",
        lambda db: Motor(seguridad if db == "seguridad" else cooperativa),
    )
    enviados: list[tuple] = []
    monkeypatch.setattr(
        alertas.eventos, "alerta", lambda _c, *datos: enviados.append(datos)
    )
    propios: list[tuple] = []
    monkeypatch.setattr(
        alertas.eventos, "acceso_personal", lambda _c, *datos: propios.append(datos)
    )
    alertas._avisar_alertas()
    assert enviados == [(3, "Intentos fallidos", 1), (3, "Intentos fallidos", 3)]
    # También a la persona dueña de la cuenta (ASVS 6.3.5)
    ((clave, hecho, usuario),) = propios
    assert (clave, usuario) == ("SOSPECHA:3:9", 9)
    assert "solicitudes rechazadas hechas con su cuenta: 4" in hecho
    assert "29/12/2026 a las 10:05" in hecho


# REQ asvs 6.3.5
def test_el_aviso_de_acceso_dice_como_desconocerlo(guardados):
    eventos.acceso_personal(MagicMock(), "SEG:1:x", "Se cambió la clave.", 7)
    (aviso,) = guardados.avisos
    assert (aviso.id_usuario, aviso.categoria, aviso.vias) == (7, "SEGURIDAD", 2)
    assert "Si no reconoce esta actividad" in aviso.texto
    assert "Cooperativa de prueba" in aviso.texto
    # K-SEG-162
    assert "Nunca le pediremos sus claves" in service.texto_del_sistema(aviso)
    guardados.existentes.add("SEG:1:x")
    eventos.acceso_personal(MagicMock(), "SEG:1:x", "Se cambió la clave.", 7)
    assert len(guardados.avisos) == 1
